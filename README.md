# Phantom-Studio

Phantom Studio 是面向 Phantom SPH 模拟的桌面应用，支持算例管理、编译运行、输出计划，以及 Sarracen 和 SPLASH 后处理。

## 启动

准备 Python 3.11 或更新版本，以及本机的 Phantom 源码。编译模拟时还需要 Phantom 所需的 Fortran 和 C 编译器。

```sh
python3 -m pip install -r requirements.txt
python3 app.py
```

macOS 可双击 `Phantom Studio.command`。启动脚本优先使用 `PHANTOM_STUDIO_PYTHON` 指定的解释器。设置好依赖后，在「路径设置」选择 Phantom 源码目录，再打开算例目录。

- 「模拟流程」支持生成 Makefile、编译、编辑参数文件及运行命令。应用启动的 Bash 命令会读取 `~/.bashrc`。顶部「环境变量」可直接打开该文件。
- 「命令帮助」按所选 Phantom checkout 索引文档命令和源码参数。常用命令保存在本机设置中。
- 「输出计划」可独立估算时间和文件数，也可在预览后写回现有 `.in`。续跑换算使用起始 dump 的单位。
- 「分析工作台」支持 Sarracen SPH 投影、截面、恒星和 sink 分析，以及基于牛顿点质量模型的 TDE 回落率估算。
- 「SPLASH」通过下拉框和勾选项配置 SPH 绘图、统计和数据转换，支持批量处理、结果预览和导出。
- 「文件查看」可编辑算例文本。「打包算例」生成 ZIP。

## SPLASH 图形化后处理

macOS 可通过 `brew install splash` 安装 SPLASH。Studio 会自动查找 Homebrew 安装，也可在 SPLASH 页点击「安装目录」，指定目录或 `splash` 程序。已验证 SPLASH 3.12.0。导出 MP4 需要 SPLASH 的视频设备与 `ffmpeg`。

1. 从算例目录选择数据。界面会自动读取可用字段及单位。选择 dump 后默认绘制 XY 密度投影，选择 `.ev` 表格后可指定横纵轴绘制曲线。点击「选中同组」可选取同前缀、同类型的可见帧。
2. 在「绘图」「统计」「转换」中选择操作。在「查找选项」中可按中文功能或 `--sink`、`--grid` 等参数定位设置。点击「查看参数」可检查并复制生成的 SPLASH 命令。
3. 运行后在「结果预览」中保存单个结果或导出全部。统计表可通过「绘制表格」直接绘图。

| 面板 | 可用功能 |
| --- | --- |
| 绘图 | SPH 投影、截面、散点、时序曲线、三视图、360° 全景和多帧 MP4。支持按字段设置等值线、矢量场、色标、范围、视角和 sink 居中。可导出 PNG、PDF、SVG、EPS。 |
| 统计 | 能量随时间、密度阈值质量、到 sink 的柱密度、极值、均方根、多粒子跟踪、逐粒子时间平均和两帧比较。 |
| 转换 | CSV、ASCII 及二进制格式转换，支持勾选输出字段。网格插值可设置 XYZ 尺寸、周期边界及密度下限。 |
| 工具 | 查看本机版本的参数与格式清单、导入 SPLASH 设置文件、打开原生交互菜单。 |

静态 SPH 投影默认按气体范围取景，勾选「包含 sink 并显示其位置」可显示 sink。双区定量分析应使用 Full dump，Studio 会在临时工作目录适配逐粒质量。粒子跟踪按数据行号逐个输出时间序列。逐行比较或相加时，请确保帧之间的粒子行顺序一致。

[Phantom 文档](https://phantomsph.readthedocs.io/en/latest/) · [SPLASH 文档](https://splash-viz.readthedocs.io/en/latest/)
