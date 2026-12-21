# Phantom-Studio

A GUI for SPH code Phantom simulation and post analysis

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
- 「文件查看」可编辑算例文本。「打包算例」生成 ZIP。

[Phantom 文档](https://phantomsph.readthedocs.io/en/latest/)
