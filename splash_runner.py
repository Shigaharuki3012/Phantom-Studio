"""Run the installed SPLASH executable in a private working directory."""
import json
from itertools import zip_longest
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys

import numpy as np

from model import dump_info


def copy_span(source, target, start, end):
    source.seek(start)
    while start < end:
        data = source.read(min(end - start, 8 << 20))
        if not data:
            raise OSError("读取 dump 时文件被截断")
        target.write(data)
        start += len(data)


def splash_dump(source, destination, header=None):
    """Make the SPLASH particle mass override run before it derives density from h."""
    header = header or dump_info(source, particle_layout=True)
    if not header or "particle_mass" not in header["fields"]:
        destination.symlink_to(source)
        return
    endian = header["endian"]
    integer = struct.Struct(endian + "i")
    insertions = []
    replacements = []
    for descriptor, count, counts, starts, groups in header["hydro_blocks"]:
        match = [(index, start, end) for index, arrays in enumerate(groups)
                 for name, start, end in arrays if name == "particle_mass"]
        if len(match) != 1 or any(name == "m" for arrays in groups for name, _, _ in arrays):
            raise ValueError("逐粒质量标签缺失或重复")
        index, start, end = match[0]
        if index not in (5, 6, 7):
            raise ValueError("未知的逐粒质量数据类型")
        updated = counts.copy()
        updated[index] -= 1
        updated[6] += 1
        replacements.append((descriptor + 12, descriptor + 44, struct.pack(endian + "8i", *updated)))
        replacements.append((start, end, b""))
        insertions.append((starts[6], starts[6], (start + 28, count, header["dtypes"][index])))
    with source.open("rb") as src, destination.open("wb") as dst:
        cursor = 0
        # Insert before replacing when the mass is already first in the real4 group.
        for start, end, data in sorted(insertions + replacements, key=lambda part: part[:2]):
            copy_span(src, dst, cursor, start)
            if isinstance(data, bytes):
                dst.write(data)
            else:
                offset, count, dtype = data
                src.seek(offset)
                dst.write(integer.pack(16) + b"m".ljust(16) + integer.pack(16))
                dst.write(integer.pack(count * 4))
                for row in range(0, count, 262144):
                    size = min(count - row, 262144)
                    raw = src.read(size * struct.calcsize(endian + dtype))
                    dst.write(np.frombuffer(raw, dtype=endian + dtype).astype(endian + "f").tobytes())
                dst.write(integer.pack(count * 4))
            cursor = end
        copy_span(src, dst, cursor, source.stat().st_size)
    print(f"{source.name} · 使用逐粒质量 m", flush=True)


def stage_files(paths, work):
    names = []
    for index, source in enumerate(paths):
        source = Path(source).absolute()
        name = source.name
        if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}", name)
                or name in names or name.startswith(("splash.", "evsplash."))):
            suffix = source.suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,10}", source.suffix) else ""
            name = f"input_{index:05d}{suffix}"
            while name in names:
                name = "_" + name
        header = dump_info(source, particle_layout=True)
        if header:
            splash_dump(source, work / name, header)
        else:
            (work / name).symlink_to(source)
        names.append(name)
    return names


def run(executable, args, work, *, answers=None, display=True, interactive=False):
    command = [executable, *args]
    if display:
        import shlex
        print("$ " + shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=work, input=answers, text=True, errors="replace",
                            stdin=subprocess.DEVNULL if answers is None and not interactive else None,
                            stdout=None if interactive else subprocess.PIPE,
                            stderr=None if interactive else subprocess.STDOUT)
    output = (result.stdout or "").replace("\0", "")
    if output and display:
        print(output, flush=True)
    failure = re.search(r"(?im)^[ \t]*(?:\*+[ \t]*)?(?:ERROR\b|Fortran runtime error|unknown command line argument).*", output)
    if result.returncode or failure:
        message = failure[0].strip() if failure else "\n".join(output.splitlines()[-4:])
        raise RuntimeError(f"SPLASH 运行失败 · {message or result.returncode}")
    return output


def read_columns(output):
    # v3.x prints a two-column menu. The prompt and option ranges are excluded.
    fields = {}
    for line in output.splitlines():
        if re.match(r"\s*\d+\)\s+\S", line):
            for match in re.finditer(r"(?:^|\s{2,})(\d+)\)\s+(.+?)(?=\s{2,}\d+\)\s|$)", line):
                name = match[2].strip()
                if name:
                    fields[int(match[1])] = name
    return dict(sorted(fields.items()))


def fields_for(executable, data, work, flags=(), *, save=False):
    output = run(executable, [*flags, data], work, answers="S\nq\n" if save else "q\n", display=False)
    fields = read_columns(output)
    if not fields:
        raise ValueError("无法读取 SPLASH 数据列。\n" + "\n".join(output.splitlines()[-12:]))
    return fields


def column_index(fields, selected, source_label=None):
    if selected.isdigit() and int(selected) in fields:
        index = int(selected)
        if source_label is None or source_label == fields[index]:
            return index
    lookup = (source_label or selected).partition(" [")[0].casefold().strip().replace("_", "")
    if lookup == "rho":
        lookup = "density"
    for index, label in fields.items():
        if label.partition(" [")[0].casefold().strip().replace("_", "") == lookup:
            return index
    raise ValueError(f"此输入缺少 SPLASH 列 {source_label or selected}，请检查所选帧的数据列。")


def render_indices(config, fields):
    indices = {}
    for key in ("x", "y", "field", "contour", "vector"):
        value = config.get(key, "")
        if value:
            indices[key] = column_index(fields, value, config["labels"].get(key))
    if not {"x", "y"} <= indices.keys():
        raise ValueError("请选择 X 和 Y 轴。")
    if indices["x"] == indices["y"]:
        raise ValueError("X 和 Y 轴必须选择不同的数据列。")
    if config["mode"] in ("projection", "slice", "movie") and "field" not in indices:
        raise ValueError("请选择要渲染的字段。")
    return indices


def set_group(path, updates):
    text = path.read_text(errors="replace")
    for name, arguments in updates.items():
        if arguments:
            pattern = rf"(?mi)^(&{name}\s*\n)([\s\S]*?)(^\s*/[ \t]*$)"
            text, count = re.subn(pattern, lambda m: m[1] + m[2] + " " + ",\n ".join(arguments) + ",\n" + m[3],
                                  text, count=1)
            if not count:
                raise ValueError(f"SPLASH 配置中缺少 {name} 选项组")
    path.write_text(text)


def fortran_bool(value):
    return ".true." if value else ".false."


def style_settings(work, config, columns):
    defaults = work / ("evsplash.defaults" if (work / "evsplash.defaults").exists() else "splash.defaults")
    prefix = defaults.stem
    style = config["style"]
    updates = {
        "plotopts": [f"iplotline={fortran_bool(config['mode'] == 'line')}"],
        "pageopts": [f"iPlotLegend={fortran_bool(style['time'])}", "interactive=.false.",
                     f"charheight={style['font']}", f"linewidth={style['linewidth']}",
                     "ipapersize=1", "ipapersizeunits=0", f"papersizex={style['width']}",
                     f"aspectratio={style['height'] / style['width']}"],
        "multi": [],
        # SPLASH 3.12's page setup resets the grid dimensions to its viewport.
        # Automatic resolution also derives pixel widths from that viewport.
        "renderopts": ["npix=0", f"icolours={style['palette']}",
                       f"ncontours={style['contours']}", f"iColourBarStyle={int(style['bar'])}",
                       f"inormalise_interpolations={fortran_bool(style['normalise'])}"],
    }
    if config.get("three_views"):
        field = columns["field"]
        updates["multi"] += ["nyplotmulti=3", "multiplotx(1:3)=1,1,2", "multiploty(1:3)=2,3,3",
                             f"irendermulti(1:3)={field},{field},{field}",
                             "x_secmulti(1:3)=3*.false.", "ivecplotmulti(1:3)=3*0",
                             "icontourmulti(1:3)=3*0"]
        updates["pageopts"] += ["nacross=3", "ndown=1", "tile=.false."]
    if config.get("panorama"):
        updates["plotopts"].append("icoordsnew=3")
    if "vector" in columns:
        updates["vectoropts"] = [f"npixvec={style.get('arrows', 32)}",
                                 f"iplotstreamlines={fortran_bool(style.get('streamlines'))}"]
    if config["format"] == "phantom" and "field" in columns:
        sinks = fortran_bool(style.get("show_sinks"))
        updates["plotopts"].extend([f"iplotpartoftype(3)={sinks}", f"plotonrenderings(3)={sinks}"])
    if style.get("weight") in ("on", "off"):
        updates["renderopts"] += ["iauto_densityweighted=.false.",
                                  f"idensityweightedinterpolation={fortran_bool(style['weight']=='on')}"]
    if config["mode"] == "line":
        updates["plotopts"].extend([f"linestyle={style.get('line_style', 1)}",
                                    f"linecolour={style.get('line_colour', 1)}"])
    ranges = config["ranges"]
    if ranges or config.get("panorama"):
        updates["pageopts"].extend(["iadaptcoords=.false.", "adjustlimitstodevice=.false."])
    # The saved limits include distant sinks even when they are hidden. Let
    # SPLASH derive the visible extent from the plotted gas unless it was set.
    fit_visible = "field" in columns and not style.get("show_sinks") and config["mode"] != "movie"
    if (fit_visible or any(config.get("rotation", []))) and not config.get("panorama") and not {"x", "y"} & ranges.keys():
        updates["pageopts"].extend(["iadaptcoords=.true.", "adjustlimitstodevice=.false."])
    if "field" in ranges or config["mode"] in ("line", "scatter") and "y" in ranges:
        updates["pageopts"].append("iadapt=.false.")
    for key, enabled in style["log"].items():
        if key in columns:
            updates["multi"].append(f"itrans({columns[key]})={int(enabled)}")
    if style["title"]:
        updates["pageopts"].append("iPlotTitles=.true.")
        (work / f"{prefix}.titles").write_text(style["title"] + "\n")
    if style.get("legend"):
        updates["pageopts"].append("iPlotStepLegend=.true.")
        (work / f"{prefix}.legend").write_text((style["legend"] + "\n") * len(config["paths"]))
    set_group(defaults, updates)
    if ranges or config.get("panorama"):
        limits = work / f"{prefix}.limits"
        rows = limits.read_text().splitlines()
        if config.get("panorama"):
            # The defaults were generated with Cartesian axes, but -360 plots phi and theta.
            rows[1] = f"{-math.pi} {math.pi}"
            rows[2] = f"0 {math.pi}"
        for key, (lo, hi) in ranges.items():
            index = columns.get(key)
            if index is not None:
                rows[index - 1] = f"{lo:.12g} {hi:.12g}"
        limits.write_text("\n".join(rows) + "\n")


def common_flags(config):
    fmt = config["format"]
    flags = {"phantom": ["-phantom"], "ascii": ["-ascii", "-ev"], "auto": []}.get(fmt, ["-f", fmt])
    if config.get("code"):
        flags.append("--code")
    elif config.get("time_unit") and fmt == "phantom":
        flags.append("--timeunits=" + config["time_unit"])
    if config.get("buffer"):
        flags.append("--buffer")
    if config.get("order"):
        flags.append("--" + config["order"])
    return flags


def camera_flags(config):
    result = [f"--angle{axis}={value}" for axis, value in zip("xyz", config.get("rotation", [])) if value]
    if config.get("centre"):
        flag, value = config["centre"]
        result.append(f"--{flag}={value}" if value else f"--{flag}")
    if config.get("keep_velocity"):
        result.append("--dontcentrevel")
    return result


def render_flags(config, indices):
    result = [*common_flags(config)]
    if config.get("three_views"):
        return [*result, "-multi", *camera_flags(config), *config["extra"]]
    if config.get("panorama"):
        result.append("-360")
    else:
        result += ["-x", str(indices["x"]), "-y", str(indices["y"])]
    for key, flag in (("field", "-r"), ("contour", "-cont"), ("vector", "-vec")):
        if key in indices:
            result += [flag, str(indices[key])]
    if config["mode"] == "slice":
        result.append(f"--xsec={config['slice']}")
    if config.get("opacity"):
        result.append(f"--kappa={config['opacity']}")
    if config.get("pixels"):
        result.extend(["-o", config["pixels"]])
    if config.get("exact"):
        result.extend(["-exact", config["exact"]])
    return [*result, *camera_flags(config), *config["extra"]]


def process_options(config):
    args = []
    mode = config["mode"]
    if config.get("selected"):
        flag = "grid" if "grid" in mode else "convert"
        args.append(f"--{flag}=" + ",".join(map(str, config["selected"])))
    if config.get("grid_size"):
        args.append("--npix=" + ",".join(map(str, config["grid_size"])))
    if config.get("periodic"):
        args.append("--periodic=" + ",".join("yes" if value else "no" for value in config["periodic"]))
    if config.get("floor") is not None:
        args.append(f"--rhomin={config['floor']}")
    return [*args, *config.get("extra", [])]


def processing_commands(config, inputs):
    args = [*common_flags(config), *config["mode"].split(), *process_options(config)]
    # SPLASH 3.12 resets nfileout to one after parsing a list of track IDs.
    if config.get("tracks"):
        return [[*args, f"--track={particle}", *inputs] for particle in config["tracks"]]
    return [[*args, *inputs]]


def artifacts_in(work, inputs):
    return [p for p in sorted(work.iterdir()) if p.is_file() and not p.is_symlink()
            and p.name not in inputs and p.suffix.lower() not in (
                ".defaults", ".limits", ".units", ".titles", ".legend", ".filenames", ".levels")]


def add_snapshots(work, inputs):
    """3.12 advertises calc plus but only implements add. Sum its CSV rows instead."""
    first, second = (work / (name + ".csv") for name in inputs)
    with first.open() as left, second.open() as right, (work / "plus.csv").open("w") as result:
        header = left.readline()
        if header != right.readline():
            raise ValueError("两帧的列或单位不同，无法相加。")
        labels = [name.strip(" \0\n") for name in header.split(",")]
        fields = [i for i, name in enumerate(labels) if name and name != "itype"]
        typed = labels[-1] == "itype"
        result.write(",".join([labels[i] for i in fields] + (["itype"] if typed else [])) + "\n")
        for a, b in zip_longest(left, right):
            if a is None or b is None:
                raise ValueError("两帧粒子数不同，无法逐行相加。")
            x, y = a.strip().split(","), b.strip().split(",")
            if typed and x[-1] != y[-1]:
                raise ValueError("两帧对应行的粒子类型不同。")
            values = [str(float(x[i]) + float(y[i])) for i in fields]
            if typed:
                values.append(x[-1])
            result.write(",".join(values) + "\n")
    first.unlink()
    second.unlink()


def execute(config, job):
    work = job / "work"
    work.mkdir()
    output = job / "results"
    output.mkdir()
    executable = config["executable"]
    operation = config["operation"]
    if operation == "help":
        text = run(executable, config["extra"], work, display=False)
        (output / "SPLASH.txt").write_text(text)
        return {"entries": [{"file": "SPLASH.txt", "preview": None}]}
    flags = common_flags(config)
    entries = []
    if operation == "render":
        paths = config["paths"]
        batches = [paths] if config["mode"] == "movie" else [[path] for path in paths]
        for i, paths_in_plot in enumerate(batches, 1):
            scene = work / f"plot-{i}"
            scene.mkdir()
            print(f"绘图 {i} / {len(batches)} · {Path(paths_in_plot[0]).name}", flush=True)
            batch = stage_files(paths_in_plot, scene)
            render_config = config
            if config.get("exact"):
                (scene / ".studio-overlay.dat").symlink_to(config["exact"])
                render_config = dict(config, exact=".studio-overlay.dat")
            fields = fields_for(executable, batch[0], scene, [*flags, *camera_flags(config)], save=True)
            columns = render_indices(config, fields)
            style_settings(scene, config, columns)
            args = render_flags(render_config, columns)
            base = f"{i:03d}-{Path(batch[0]).stem}"
            format = config["extension"]
            types = [format] if format in ("png", "mp4") else [format, "png"]
            output_preview = None
            for extension in types:
                name = f"{base}.{extension}"
                options = args
                if extension != format and config.get("pixels"):
                    options = render_flags(dict(render_config, pixels=""), columns)
                run(executable, [*options, "-dev", name, *batch], scene, answers="q\n")
                path = scene / name
                if not path.is_file() or not path.stat().st_size:
                    raise ValueError(f"SPLASH 未生成 {name}，请检查数据、绘图设备和日志。")
                shutil.move(path, output / name)
                if extension == "png":
                    output_preview = name
            entries.append({"file": f"{base}.{format}", "preview": output_preview})
            if format != "mp4":
                for path in artifacts_in(scene, batch):
                    name = f"{i:03d}-{path.name}"
                    shutil.move(path, output / name)
                    entries.append({"file": name, "preview": None})
            shutil.rmtree(scene)
    else:
        inputs = stage_files(config["paths"], work)
        if operation == "columns":
            return {"columns": fields_for(executable, inputs[0], work, flags)}
        if operation == "native":
            for source in config.get("settings", []):
                path = Path(source)
                if path.name in inputs:
                    raise ValueError("设置文件与输入文件同名。")
                shutil.copyfile(path, work / path.name)
            run(executable, [*flags, *config["extra"], *inputs], work, interactive=True)
        else:
            if config.get("levels"):
                (work / "massaboverho.levels").write_text("\n".join(map(str, config["levels"])) + "\n")
            for args in processing_commands(config, inputs):
                run(executable, args, work, answers="q\n")
            if config.get("add_pair"):
                add_snapshots(work, inputs)
        for path in artifacts_in(work, inputs):
            shutil.move(path, output / path.name)
            entries.append({"file": path.name,
                            "preview": path.name if path.suffix.lower() in (".png", ".jpg") else None})
        if not entries and operation != "native":
            raise ValueError("SPLASH 未生成可导出的结果，请查看日志。")
    return {"entries": entries}


if __name__ == "__main__":
    job = Path(sys.argv[1])
    try:
        result = execute(json.loads((job / "config.json").read_text()), job)
        (job / "manifest.json").write_text(json.dumps(result))
    except (ValueError, RuntimeError, OSError) as exc:
        print(str(exc), flush=True)
        (job / "error.txt").write_text(str(exc))
        sys.exit(1)
    finally:
        shutil.rmtree(job / "work", ignore_errors=True)
