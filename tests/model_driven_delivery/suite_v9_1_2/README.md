# 从 9.1.1 重建 9.1.2

在仓库根目录执行以下命令。构建器验证输入 ZIP 的 SHA-256，拒绝覆盖已存在的输出。

```sh
python3 -I -S -B tests/model_driven_delivery/suite_v9_1_2/build.py 原版9.1.1.zip 新的9.1.2.zip
```

本版更新两轮 Excel 交付的验收规则，保留原业务用例与附件。固定名称按用户指令检查，自选修订名按该轮第一次发布回执检查。验收同时检查最终答复中的实际文件名，以及续改动作使用的上一笔文件名和 SHA-256。

在解压目录执行 `python3 -I -S -B run_model_suite.py check` 核对套件。执行 `python3 -I -S -B -m unittest discover -s tests` 运行验收器自测。真实模型结果须另行记录。
