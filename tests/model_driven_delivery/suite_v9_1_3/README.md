# 9.1.3 连续修订验收套件

在仓库根目录从已校验的 9.1.2 ZIP 重建本版。输出路径须为新文件。

```sh
python3 -I -S -B tests/model_driven_delivery/suite_v9_1_3/build.py 原版9.1.2.zip 新版9.1.3.zip
```

在解压目录执行 `python3 -I -S -B run_model_suite.py check` 核对库存及附件，再用 `python3 -I -S -B -m unittest discover -s tests` 运行评分器自测。连续修订评估依赖原始任务目录，主文件与归档的文件身份需在原地核验。
