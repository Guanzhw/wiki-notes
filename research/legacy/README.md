# 冻结的旧版运行时

这里保留升级前的 R01–R07、旧数据库格式、兼容性测试和原说明，供复现实验和生成迁移测试库。产品从仓库根目录的 `plugin/` 加载，不依赖这里的代码。旧实验分数只适用于当时的代码和评测协议。

在仓库根目录运行旧测试时先切换目录，以便 Python 从此处导入原版 `plugin`。

```sh
cd research/legacy
python3 -B -m unittest discover -s plugin
```

旧测试使用单独的临时存储，候选源码保留在[原实验目录](../../candidates)。在用的知识库请按[当前迁移说明](../../plugin/README.md)升级。
