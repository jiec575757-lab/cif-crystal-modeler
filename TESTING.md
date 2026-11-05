# 仓库验证说明

## 历史 V1.0 冻结证据

选定回归 `118 passed` 的日志和构建记录保存在 `test1/软著_V1.0/05_版本与构建证据/`。这些结果对应当时的本机环境，不表示任意新机器已完成验收。

## 克隆后的检查

在 `test1` 中安装软件及 pytest：

```bash
python -m pip install . pytest
python -m pytest -q tests/test_site_consistency.py tests/test_symmetry_export.py tests/test_python_library.py
```

其中包含独立的配位一致性、CIF 对称性回读、公共 API 与示例结构展示测试。部分测试需要可选 IPython 依赖，可通过 `python -m pip install '.[notebook]'` 安装。

完整测试目录还包含需要本机 MP 数据集、原始目标结构、GPU 后端或 GUI 环境的专项测试。下载数据库和历史输出未随仓库分发；不能把完整目录在缺少这些输入时的失败理解为已执行了这些数据集的验证。需要对应输入时按 `test2` 脚本或项目文档重新准备。

## 本次上传副本

本次只调整旧测试脚本的凭据读取方式、首页和链接；保留验证过的 V1.0 安装包及软著材料原文件。副本变动和来源哈希见 `UPLOAD_MANIFEST.json`。上传前的实际源码冒烟、打包结果将记录在 `UPLOAD_VERIFICATION.json`。

原生 Windows、真实浏览器 WebGL 和实验生成链路的真实模型推理尚未完成整体验收。
