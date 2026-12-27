"""Phantom binary metadata, physical units and run-file editing."""
from dataclasses import dataclass
from datetime import datetime
import math
import os
from pathlib import Path
import re
import stat
import struct
import tempfile

# src/main/physcon.f90
G = 6.672041e-8
C = 2.997924e10
MSUN = 1.9891e33
RSUN = 6.959500e10
DAY = 86400.0
YEAR = 365.25 * DAY
CODE_TIME = "当前 code time"
DESIGN_TIME = "自定质量与距离单位"

# Unit names and CGS values used by select_unit in src/main/units.f90.
MASS_UNITS = {
    "solarm msun": MSUN,
    "earthm mearth": 5.979e27,
    "jupiterm mjup mjupiter": 1.89813e30,
    "ceresm mceres": 8.958e23,
    "g grams": 1.,
}
LENGTH_UNITS = {
    "solarr rsun": RSUN,
    "jupiterr rjup rjupiter": 7.1492e9,
    "earthr rearth": 6.371315e8,
    "au": 1.496e13,
    "ly lightyear": 9.4605e17,
    "pc parsec": 3.086e18,
    "kpc kiloparsec": 3.086e21,
    "mpc megaparsec": 3.086e24,
    "km kilometres kilometers": 1e5,
    "cm centimetres centimeters": 1.,
}


def number(value):
    result = float(str(value).strip().replace("D", "e").replace("d", "e"))
    if not math.isfinite(result):
        raise ValueError("需要有限数值")
    return result


def positive(value):
    result = number(value)
    if result <= 0:
        raise ValueError("数值必须大于零")
    return result


def options(text):
    result = {}
    for line in text.splitlines():
        line = re.split(r"[!#]", line, 1)[0]
        key, sep, value = line.partition("=")
        if sep:
            result[key.strip().lower()] = value.strip().strip("'\"")
    return result


def load_options(path):
    return options(path.read_text(encoding="utf-8")) if path.is_file() else {}


def patch_options(text, updates):
    """Preserve whitespace, comments, other options and the original line endings."""
    newline = "\r\n" if "\r\n" in text else "\n"
    for key, value in updates.items():
        pattern = rf"(?im)^([ \t]*{re.escape(key)}[ \t]*=[ \t]*)([^!# \t\r\n]+)"
        text, count = re.subn(pattern, lambda match: match[1] + str(value), text)
        if count > 1:
            raise ValueError(f"{key} 存在多处定义，请先检查文件")
        if not count:
            if key in options(text):
                raise ValueError(f"{key} 缺少有效值")
            if text and not text.endswith("\n"):
                text += newline
            text += f"{key:>20} = {value}{newline}"
    return text


def save_checked(path, original, updated, *, make_backup=True):
    """Reject stale edits and atomically replace a single file."""
    if path.is_symlink():
        raise ValueError("请选择链接指向的原文件")
    data = updated.encode("utf-8") if isinstance(updated, str) else updated
    if original == data:
        return None
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
    backup = None
    try:
        current = path.read_bytes() if path.exists() else None
        if current != original:
            raise ValueError("文件已被外部程序更新，请刷新后再写入")
        if current is not None:
            mode = stat.S_IMODE(path.stat().st_mode)
            if make_backup:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                backup = path.with_name(f"{path.name}.{stamp}.bak")
                fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode & 0o600)
                try:
                    with os.fdopen(fd, "wb") as fp:
                        fp.write(current)
                        fp.flush()
                        os.fsync(fp.fileno())
                except OSError:
                    backup.unlink()
                    raise
            temp_path.chmod(mode)
            os.replace(temp_path, path)
        else:
            os.link(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
    return backup


@dataclass(frozen=True)
class Units:
    mass: float
    length: float
    time: float

    @classmethod
    def from_header(cls, header):
        return cls(*(positive(header[key]) for key in ("umass", "udist", "utime")))

    @classmethod
    def newtonian(cls, mass_unit, dist_unit):
        mass = physical_value(mass_unit, 1., "mass")
        length = physical_value(dist_unit, 1., "length")
        return cls(mass, length, positive(math.sqrt(length**3 / (G * mass))))

    @property
    def gravity(self):
        return G * self.mass * self.time**2 / self.length**3


def physical_value(raw, scale, dimension=None):
    """Parse scalar times a Phantom unit. Bare scalars use the caller's scale."""
    value = str(raw).strip().lower()
    match = re.fullmatch(
        r"(?:(?P<factor>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[ed][+-]?\d+)?)[ \t]*\*?[ \t]*)?"
        r"(?P<unit>[a-z]+)", value)
    if not match:
        return positive(value) * scale
    groups = {"mass": MASS_UNITS, "length": LENGTH_UNITS}
    allowed = groups[dimension] if dimension else MASS_UNITS | LENGTH_UNITS
    for names, unit in allowed.items():
        if match["unit"] in names.split():
            return positive(positive(match["factor"] or 1) * unit)
    raise ValueError(f"无法识别单位 {value}")


def setup_units(setup):
    if "mass_unit" not in setup or "dist_unit" not in setup:
        return None
    return Units.newtonian(setup["mass_unit"], setup["dist_unit"])


def time_scales(star_mass, star_radius, bh_mass):
    """Seconds per selected time unit, with physical inputs in solar units."""
    sun_time = math.sqrt(RSUN**3 / (G * MSUN))
    return {
        "恒星动力学时间  t_dyn": sun_time * math.sqrt(star_radius**3 / star_mass),
        "常规  M☉ · R☉": sun_time,
        "黑洞质量制  M_BH · R☉": sun_time / math.sqrt(bh_mass),
        "几何单位  GM_BH / c³": G * bh_mass * MSUN / C**3,
        "秒  s": 1., "分钟  min": 60., "小时  h": 3600., "天  d": DAY, "年  yr": YEAR,
    }


def time_scale(unit, star_mass=1., star_radius=1., bh_mass=1., *, code_time=None, design_time=None):
    """Return seconds per time unit. Stellar and black-hole inputs use solar units."""
    if unit == CODE_TIME:
        if code_time is None:
            raise ValueError("缺少当前算例的 code time")
        return positive(code_time)
    if unit == DESIGN_TIME:
        if design_time is None:
            raise ValueError("请设置 mass_unit 和 dist_unit")
        return positive(design_time)
    try:
        return positive(time_scales(star_mass, star_radius, bh_mass)[unit])
    except KeyError as exc:
        raise ValueError(f"未知时间单位 {unit}") from exc


@dataclass(frozen=True)
class Plan:
    end: float
    interval: float
    every: int
    total: int
    full: int


def schedule(start, end, interval, every, nout=-1, cap=-1):
    if end <= start or interval <= 0 or not 1 <= every <= 10000:
        raise ValueError("需要 tmax > 起始时间、dtmax > 0 和 1 ≤ nfulldump ≤ 10000")
    if nout == 0:
        raise ValueError("Phantom 不接受 nout = 0")
    ratio = (end - start) / interval
    steps = max(1, math.ceil(ratio - 8 * math.ulp(ratio)))
    stride = max(1, nout)
    total = steps // stride
    full = total // every
    # io_control.f90 promotes the final scheduled output to a full dump.
    if steps % stride == 0 and total % every:
        full += 1
    if cap > 0 and full >= cap:
        total = min(total, cap * every)
        full = cap
    return Plan(end, interval, every, total, full)


def plan_for_count(start, duration, total, target_full, nout=-1):
    if not 1 <= target_full <= total or duration <= 0:
        raise ValueError("需要正时长，且 1 ≤ Full 数 ≤ 新增总数")
    # The final output can be promoted, so the count is ceil(total / every).
    # Either integer adjacent to the continuous solution may be closer.
    lower = min(10000, total // target_full)
    every = min((lower, min(10000, lower + 1)),
                key=lambda n: abs(math.ceil(total / n) - target_full))
    return schedule(start, start + duration, duration / (total * max(1, nout)), every, nout)


def dump_info(path, *, particle_layout=False):
    """Read tagged Fortran records and skip payloads. No particle arrays are loaded."""
    with path.open("rb") as fp:
        prefix = fp.read(4)
        if len(prefix) != 4:
            return None
        layouts = {20: ("i", "f"), 24: ("i", "d"), 36: ("q", "f"), 40: ("q", "d")}
        endian = "<" if int.from_bytes(prefix, "little") in layouts else ">"
        integer = struct.Struct(endian + "i")
        size = integer.unpack(prefix)[0]
        if size not in layouts:
            return None
        itype, rtype = layouts[size]
        capture = fp.read(size)
        if len(capture) < size:
            return None
        values = struct.unpack(endian + itype + rtype + itype * 3, capture)
        if values[:3] != (60769, 60878., 60878) or values[-1] != 690706:
            return None
        if fp.read(4) != prefix:
            raise ValueError("起始记录不完整")

        def record(expected, skip=False):
            marker = fp.read(4)
            if len(marker) != 4 or integer.unpack(marker)[0] != expected:
                raise ValueError("记录长度不符，文件可能仍在写入")
            if skip:
                fp.seek(expected, 1)
                data = None
            else:
                data = fp.read(expected)
            if fp.read(4) != marker:
                raise ValueError("记录未闭合，文件可能仍在写入")
            return data

        ident = record(100).decode("ascii").strip()
        if not ident.startswith(("FT:", "ST:")):
            raise ValueError(f"不支持的 dump 标识 {ident[:24]}")
        header = {"name": path.name, "kind": "Full" if ident[0] == "F" else "Small",
                  "identifier": ident}
        dtypes = [itype, "b", "h", "i", "q", rtype, "f", "d"]
        for dtype in dtypes:
            count = integer.unpack(record(4))[0]
            if not 0 <= count <= 100000:
                raise ValueError("异常头部长度")
            if count:
                tags = record(16 * count)
                fmt = struct.Struct(f"{endian}{count}{dtype}")
                for index, value in enumerate(fmt.unpack(record(fmt.size))):
                    key = tags[16 * index:16 * (index + 1)].decode("ascii").strip()
                    header.setdefault(key, value)
        blocks = integer.unpack(record(4))[0]
        ranks = int(header.get("nblocks", 1))
        if not 1 <= ranks <= blocks <= 10**6 or blocks % ranks:
            raise ValueError("数据块数异常")
        fields = set()
        hydro_blocks = []
        for _ in range(ranks):
            descriptors_start = fp.tell()
            descriptors = [struct.unpack(endian + "q8i", record(40)) for _ in range(blocks // ranks)]
            for index, (length, *counts) in enumerate(descriptors):
                if length < 0 or min(counts) < 0 or sum(counts) > 100000:
                    raise ValueError("粒子数组长度异常")
                groups = []
                starts = []
                for dtype, count in zip(dtypes, counts):
                    if particle_layout and index == 0:
                        starts.append(fp.tell())
                        groups.append([])
                    for _ in range(count):
                        offset = fp.tell()
                        name = record(16).decode("ascii").strip()
                        if index == 0:
                            fields.add(name)
                        record(length * struct.calcsize(endian + dtype), skip=True)
                        if particle_layout and index == 0:
                            groups[-1].append((name, offset, fp.tell()))
                if particle_layout and index == 0:
                    hydro_blocks.append((descriptors_start, length, counts, starts, groups))
        header["fields"] = sorted(fields)
        header["time"] = number(header["time"])
        if particle_layout:
            header["hydro_blocks"] = hydro_blocks
            header["endian"] = endian
            header["dtypes"] = dtypes
        return header


def scan(directory):
    rows, errors = [], []
    for path in directory.iterdir():
        if path.name.startswith(".") or not path.is_file():
            continue
        try:
            header = dump_info(path)
            if header:
                rows.append(header)
            elif re.search(r"_\d{4,}(?:\.tmp)?$", path.name):
                errors.append(f"{path.name} · 无法识别 Phantom 文件头")
        except (OSError, ValueError, KeyError, struct.error) as exc:
            errors.append(f"{path.name} · {exc}")
    return sorted(rows, key=lambda row: (row["time"], row["name"])), errors
