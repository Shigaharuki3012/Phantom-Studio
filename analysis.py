"""Run the selected Sarracen in an isolated process. All arrays are in code units until export."""
import json
from pathlib import Path
import sys

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial.transform import Rotation

from model import DAY, MSUN, RSUN, YEAR, Units, dump_info, positive

SINK_COLUMNS = [
    ("m", "质量 [M☉]", "mass", MSUN),
    ("maccreted", "累计吸积 [M☉]", "mass", MSUN),
    ("mdotav", "平均吸积率 [M☉/yr]", "accretion", MSUN / YEAR),
    ("x", "x [R☉]", "length", RSUN),
    ("y", "y [R☉]", "length", RSUN),
    ("z", "z [R☉]", "length", RSUN),
    ("vx", "vx [km/s]", "speed", 1e5),
    ("vy", "vy [km/s]", "speed", 1e5),
    ("vz", "vz [km/s]", "speed", 1e5),
    ("h", "吸积半径 [R☉]", "length", RSUN),
    ("hsoft", "软化长度 [R☉]", "length", RSUN),
]


def import_sarracen(folder):
    if folder:
        root = Path(folder).expanduser().resolve()
        if root.name == "sarracen" and (root / "__init__.py").is_file():
            root = root.parent
        if not (root / "sarracen" / "__init__.py").is_file():
            raise ValueError("请选择含 __init__.py 的 sarracen 包目录，或其上一级目录")
        sys.path.insert(0, str(root))
    import sarracen
    print(f"Sarracen {getattr(sarracen, '__version__', '')} · {sarracen.__file__}")
    return sarracen


def read_particles(path, reader):
    result = reader.read_phantom(str(path), separate_types="sinks")
    return result if isinstance(result, list) else (result, None)


def masses(gas, meta):
    for name in ("particle_mass", "mass", "m"):
        if name in gas:
            mass = gas[name].to_numpy(float)
            break
    else:
        name = "massoftype"
        mass = np.full(len(gas), positive(meta[name]))
    if np.any(mass <= 0) or not np.all(np.isfinite(mass)):
        raise ValueError(f"{name} 含有非正或非有限粒子质量，请检查初态和编译选项")
    print(f"质量来源 {name} · 单粒质量 {mass.min():.6g} 至 {mass.max():.6g} code")
    return mass


def sink_table(sinks, units):
    if sinks is None or sinks.empty:
        return None
    scales = {"mass": units.mass, "length": units.length, "speed": units.length / units.time,
              "accretion": units.mass / units.time}
    columns = [entry for entry in SINK_COLUMNS if entry[0] in sinks]
    values = np.column_stack([
        sinks[key].to_numpy(float) * scales[scale] / divisor
        for key, _, scale, divisor in columns
    ])
    rows = [[i, *(float(v) if np.isfinite(v) else None for v in row)]
            for i, row in enumerate(values, 1)]
    return {"headers": ["Sink 行号", *(title for _, title, _, _ in columns)], "rows": rows}


def sink_history(paths, reader, current_path, current_sinks, current_meta):
    rows = []
    for path in map(Path, paths):
        meta = current_meta if path == current_path else dump_info(path)
        if not meta or meta["kind"] != "Full":
            continue
        sinks = current_sinks if path == current_path else read_particles(path, reader)[1]
        units = Units.from_header(meta)
        mass = np.nan
        accreted = np.nan
        if sinks is not None and not sinks.empty:
            if "m" in sinks:
                mass = sinks["m"].sum(min_count=len(sinks)) * units.mass / MSUN
            if "maccreted" in sinks:
                accreted = sinks["maccreted"].sum(min_count=len(sinks)) * units.mass / MSUN
        else:
            mass = accreted = 0.
        rows.append((meta["time"] * units.time / DAY, len(sinks) if sinks is not None else 0, mass, accreted))
    if rows:
        return np.array(sorted(rows, key=lambda row: row[0]), dtype=float)


def render_projection(gas, sinks, xyz, mass, units, config, reader, info, arrays):
    from matplotlib.figure import Figure

    plane = config["plane"]
    x, y = plane
    z, = set("xyz") - {x, y}
    axis_order = ["xyz".index(axis) for axis in (x, y, z)]
    scale = units.length / RSUN
    render = config.get("render", {})
    target = render.get("target", "rho" if mass is not None else "number")
    if target == "rho" and mass is None:
        raise ValueError("Small dump 缺少逐粒质量或实际密度，请选择 number")
    if target not in gas and target not in ("rho", "number"):
        raise ValueError(f"当前 dump 缺少渲染字段 {target}")
    snapshot = gas.copy()
    snapshot["_render_mass"] = mass if mass is not None else np.ones(len(gas))
    snapshot.mcol = "_render_mass"
    hfact = positive(gas.params.get("hfact", 1.2))
    if "hfact" not in snapshot.params:
        snapshot.params = {**gas.params, "hfact": hfact}
        print("该帧缺少 hfact，密度和 SPH 权重使用默认 hfact = 1.2")
    if target == "number":
        # Number density is independent of the particle mass and has the same SPH kernel.
        snapshot["_render_number"] = (hfact / gas["h"].to_numpy(float)) ** 3
        snapshot["_render_mass"] = 1.
        snapshot.rhocol = "_render_number"

    rotation = render.get("rotation")
    sink_positions = None
    if sinks is not None and {"x", "y", "z"}.issubset(sinks):
        sink_positions = sinks[["x", "y", "z"]].to_numpy(float)[:, axis_order]
    ordered = xyz[:, axis_order]
    if rotation is not None:
        rot = Rotation.from_euler("zyx", rotation, degrees=True)
        centre = (ordered.min(axis=0) + ordered.max(axis=0)) / 2
        if render.get("origin") == "com":
            centre = np.average(ordered, axis=0, weights=mass)
        elif render.get("origin") == "origin":
            centre = np.zeros(3)
        ordered = rot.apply(ordered - centre) + centre
        if sink_positions is not None:
            sink_positions = rot.apply(sink_positions - centre) + centre
        snapshot.loc[:, [x, y, z]] = ordered
    if sink_positions is not None:
        arrays["projected_sinks"] = sink_positions[:, :2] * scale

    def bounds(values, requested):
        low, high = values.min(), values.max()
        margin = max((high - low) * .03, np.median(gas["h"]) * .1)
        limits = [low - margin, high + margin]
        if requested:
            limits = [default if supplied is None else supplied / scale
                      for default, supplied in zip(limits, requested)]
        if limits[0] >= limits[1]:
            raise ValueError("渲染边界的上限必须大于下限")
        return limits

    kernel_name = render.get("kernel", "cubic")
    kernel = {
        "cubic": reader.kernels.CubicSplineKernel,
        "quartic": reader.kernels.QuarticSplineKernel,
        "quintic": reader.kernels.QuinticSplineKernel,
    }[kernel_name]()
    slice_at = render.get("xsec")
    column = slice_at is None
    normalized = render.get("normalize", target not in ("rho", "number"))
    weighted = render.get("dens_weight")
    if weighted is None:
        weighted = column and target not in ("rho", "number")
    xlim = bounds(ordered[:, 0], render.get("xlim"))
    ylim = bounds(ordered[:, 1], render.get("ylim"))
    fig = Figure()
    # Sarracen normalizes empty pixels as 0/0 before converting them to zero.
    with np.errstate(invalid="ignore", divide="ignore"):
        axis = snapshot.render(
            "_render_number" if target == "number" else target,
            x=x, y=y, z=z, xsec=None if column else slice_at / scale, kernel=kernel,
            x_pixels=render.get("xpixels", 500), y_pixels=render.get("ypixels", 500),
            xlim=tuple(xlim), ylim=tuple(ylim), exact=render.get("exact", False),
            backend="cpu", integral_samples=render.get("samples", 1000),
            normalize=normalized, dens_weight=weighted, hmin=render.get("hmin", True),
            ax=fig.subplots(), cbar=False,
        )
    image = np.asarray(axis.images[0].get_array(), dtype=float)
    unit_label = "code"
    factor = 1.
    if target == "rho":
        factor = units.mass / units.length**3
        unit_label = r"g cm$^{-3}$"
        if column and not normalized and not weighted:
            factor *= units.length
            unit_label = r"g cm$^{-2}$"
        elif not normalized and weighted:
            factor = 1.
            unit_label = "code"
    if target == "number":
        factor = scale**-3
        unit_label = r"N $R_{\odot}^{-3}$"
        if column and not normalized and not weighted:
            factor *= scale
            unit_label = r"N $R_{\odot}^{-2}$"
        elif not normalized and weighted:
            factor = 1.
            unit_label = "code"
    values = image * factor
    arrays["image"] = values
    arrays["extent"] = np.array(xlim + ylim) * scale
    info["image"] = {"label": f"{target}  [{unit_label}]",
                     "scale": render.get("scale", "log"), "column": column}
    print(f"Sarracen SPH · {plane.upper()} · {target} · {image.shape[1]} × {image.shape[0]}")


def squared_norm(vector):
    return np.einsum("ij,ij->i", vector, vector)


def centre(xyz, density):
    count = min(256, len(xyz))
    top = np.argpartition(density, -count)[-count:]
    return np.average(xyz[top], axis=0, weights=density[top]), top


def spherical_potential(radius, mass, gravity):
    # Spherical shell approximation around the density peak, excluding self interaction.
    order = np.argsort(radius)
    r = np.maximum(radius[order], 1e-30)
    m = mass[order]
    inside = np.cumsum(m) - m
    outer = np.zeros_like(m)
    outer[:-1] = np.cumsum((m[1:] / r[1:])[::-1])[::-1]
    phi = np.empty_like(r)
    phi[order] = -gravity * (inside / r + outer)
    return phi


def stripped_masks(method, pos, vel, mass, density, gas, meta, bh_mass, gravity):
    if method == "all":
        return {"All gas": np.ones(len(mass), dtype=bool)}
    center, top = centre(pos, density)
    offset = pos - center
    radius = np.linalg.norm(offset, axis=1)
    separation = np.linalg.norm(center)
    if separation <= 0:
        raise ValueError("密度中心与黑洞重合，无法计算残核")
    masks = {}
    if method in ("both", "bernoulli"):
        if "u" not in gas or int(meta.get("ieos", 0)) != 2:
            raise ValueError("Bernoulli 判据需要 ieos=2 和内能 u。可改用 Hill 或全部气体")
        velocity = np.average(vel[top], axis=0, weights=density[top])
        phi = spherical_potential(radius, mass, gravity)
        mu = gravity * bh_mass
        tide = mu * (1 / separation - 1 / np.linalg.norm(pos, axis=1)
                     - offset @ center / separation**3)
        enthalpy = positive(meta["gamma"]) * gas["u"].to_numpy(float)
        bernoulli = 0.5 * squared_norm(vel - velocity) + enthalpy + phi + tide
        if not np.all(np.isfinite(bernoulli)):
            raise ValueError("Bernoulli 能量出现非有限值")
        masks["Bernoulli"] = bernoulli >= 0
    if method in ("both", "hill"):
        remnant = mass.sum()
        for _ in range(100):
            hill = separation * (remnant / (3 * bh_mass))**(1 / 3)
            bound = radius < hill
            updated = mass[bound].sum()
            if updated == remnant:
                break
            remnant = updated
        else:
            raise ValueError("Hill 半径在 100 次迭代内未收敛")
        masks["Hill"] = ~bound
    return masks


def energy_distribution(energy, mass, bandwidth, mu, units):
    """Mass-weighted, grid-based Gaussian KDE and Kepler return-period mapping."""
    curves = {}
    if not energy.size:
        return curves
    sigma = np.sqrt(np.average((energy - np.average(energy, weights=mass))**2,
                               weights=mass)) * bandwidth
    if sigma <= 0:
        return curves
    low, high = energy.min() - 5 * sigma, energy.max() + 5 * sigma
    bins = int(np.clip((high - low) * 6 / sigma, 2048, 65536))
    hist, edges = np.histogram(energy, bins=bins, range=(low, high), weights=mass)
    step = edges[1] - edges[0]
    grid = (edges[:-1] + edges[1:]) / 2
    dmde = gaussian_filter1d(hist / step, sigma / step, mode="constant", truncate=5)
    escale = (units.length / units.time)**2
    curves["energy"] = (grid * escale, dmde * units.mass / MSUN / escale)
    negative = energy[energy < 0]
    if negative.size < 2 or negative.min() == negative.max():
        return curves
    period = 2 * np.pi * mu / (-2 * negative)**1.5
    time = np.geomspace(period.min(), period.max(), 1200)
    orbital = -0.5 * (2 * np.pi * mu / time)**(2 / 3)
    rate = np.interp(orbital, grid, dmde) * (-2 * orbital) / (3 * time)
    curves["fallback"] = (time * units.time / DAY, rate * units.mass / MSUN * YEAR / units.time)
    return curves


def analyze(config):
    path = Path(config["file"])
    print(f"读取 {path}")
    meta = dump_info(path)
    if not meta:
        raise ValueError("无法读取 Phantom dump")
    reader = import_sarracen(config["sarracen"])
    gas, sinks = read_particles(path, reader)
    if "itype" in gas:
        gas = gas.loc[gas.itype == 1]
    units = Units.from_header(meta)
    full = meta["kind"] == "Full"
    arrays = {}
    info = {"name": path.name, "time": meta["time"], "mtime": path.stat().st_mtime_ns, "count": len(gas),
            "mass": None, "series": {}, "summary": [], "config": config,
            "sinks": sink_table(sinks, units)}
    print(f"{meta['kind']} · t = {meta['time']:.7g} · 活跃气体粒子 {len(gas):,}")

    def curve(key, label, x, y):
        names = info["series"].setdefault(key, [])
        arrays[f"{key}_{len(names)}"] = np.column_stack((x, y))
        names.append(label)

    if info["sinks"]:
        print(f"本帧 {len(info['sinks']['rows'])} 个 sink")
    if config.get("history"):
        history = sink_history(config["history"], reader, path, sinks, meta)
        if history is not None:
            arrays["sink_history"] = history
            t, count, totals, accreted = history.T
            for key, title, values in (
                ("sink_mass", "Sink mass", totals),
                ("sink_accreted", "Accreted mass", accreted),
                ("sink_count", "Sink count", count),
            ):
                valid = np.isfinite(values)
                if valid.any():
                    curve(key, title, t[valid], values[valid])
            print(f"Sink 跨帧统计 · {len(history)} 个 full dump")
    render_only = config.get("mode") == "render"
    if config["physics"] == "sink" and not render_only:
        if not info["sinks"] and "sink_history" not in arrays:
            raise ValueError("所选数据帧没有 sink 粒子")
        return info, arrays
    if not len(gas):
        if info["sinks"] and not render_only:
            return info, arrays
        raise ValueError("没有找到活跃的气体粒子")
    xyz = gas[["x", "y", "z"]].to_numpy(float)
    if not np.isfinite(xyz).all():
        raise ValueError("存在非有限粒子坐标")
    mass = masses(gas, meta) if full else None
    if full:
        info["mass"] = float(mass.sum() * units.mass / MSUN)
    if render_only or not full:
        render_projection(gas, sinks, xyz, mass, units, config, reader, info, arrays)
        return info, arrays
    try:
        render_projection(gas, sinks, xyz, mass, units, config, reader, info, arrays)
    except (ValueError, KeyError, RuntimeError) as exc:
        print(f"投影未生成 · {exc}")
    density = mass * (positive(meta["hfact"]) / gas["h"].to_numpy(float))**3
    center, _ = centre(xyz, density)
    radius = np.linalg.norm(xyz - center, axis=1)
    shell, edges = np.histogram(radius, bins=150, range=(0, radius.max()), weights=mass)
    volume = 4 * np.pi / 3 * np.diff(edges**3)
    valid = shell > 0
    curve("density", "Gas", (edges[:-1] + edges[1:])[valid] / 2 * units.length / RSUN,
          shell[valid] / volume[valid] * units.mass / units.length**3)
    if config["physics"] != "tde":
        return info, arrays
    if not {"vx", "vy", "vz"}.issubset(gas):
        raise ValueError("此帧缺少速度分量")
    vel = gas[["vx", "vy", "vz"]].to_numpy(float)
    if config["source"] == "sink":
        if sinks is None or not len(sinks):
            raise ValueError("当前 dump 没有 sink，请改用固定外势或检查初态")
        if not {"m", "x", "y", "z", "vx", "vy", "vz"}.issubset(sinks):
            raise ValueError("该帧缺少 sink 的轨道数据")
        choice = config.get("sink_index")
        if choice is not None and not 0 <= choice < len(sinks):
            raise ValueError("指定的 sink 行号超出该帧范围")
        index = int(np.nanargmax(sinks["m"].to_numpy(float))) if choice is None else choice
        hole = sinks.iloc[index]
        bh_mass = positive(hole["m"])
        xyz = xyz - hole[["x", "y", "z"]].to_numpy(float)
        vel = vel - hole[["vx", "vy", "vz"]].to_numpy(float)
        reference = "最大质量" if choice is None else "指定"
        print(f"以{reference} sink 为参考系 · 行号 {index + 1} / {len(sinks)}")
    else:
        bh_mass = positive(config["bh_mass"])
        print("固定外势 · 黑洞位于原点，速度为零")
    mu = units.gravity * bh_mass
    distance = np.linalg.norm(xyz, axis=1)
    if np.any(distance == 0) or not np.isfinite(vel).all():
        raise ValueError("存在 r = 0 或非有限速度，无法计算轨道能量")
    energy = 0.5 * squared_norm(vel) - mu / distance
    info["bh_mass"] = float(bh_mass)
    print(f"牛顿点质量 · M_BH = {bh_mass:.7g} code · G = {units.gravity:.7g}")
    masks = stripped_masks(config["method"], xyz, vel, mass, density, gas, meta,
                           bh_mass, units.gravity)
    for label, mask in masks.items():
        fallback = mask & (energy < 0)
        selected_mass = float(mass[mask].sum() * units.mass / MSUN)
        returning = float(mass[fallback].sum() * units.mass / MSUN)
        info["summary"].append([label, selected_mass, returning, int(fallback.sum())])
        print(f"{label} · 选中 {mask.sum():,} 粒 / {selected_mass:.6g} M☉ · "
              f"负能 {fallback.sum():,} 粒 / {returning:.6g} M☉")
        curves = energy_distribution(energy[mask], mass[mask], positive(config["bandwidth"]), mu, units)
        for key, (x, y) in curves.items():
            curve(key, label, x, y)
        if "fallback" not in curves:
            print(f"{label} · 缺少足够的不同负能样本，无法生成回落率")
        else:
            days, rates = curves["fallback"]
            integral = np.trapezoid(rates, days) / 365.25
            print(f"{label} · 首次回落 {days[0]:.6g} 天 · 平滑曲线积分 {integral:.6g} M☉")
    return info, arrays


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    settings = json.loads((directory / "input.json").read_text())
    details, data = analyze(settings)
    np.savez(directory / "data.npz", **data)
    (directory / "result.json").write_text(json.dumps(details, allow_nan=False))
