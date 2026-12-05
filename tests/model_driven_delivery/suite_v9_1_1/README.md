# 从原 9.1 重建 9.1.1 测试套件

在仓库根目录使用 Python 3 和 Git 执行以下命令。第二个 ZIP 路径必须尚不存在。输入文件的 SHA-256 固定为 `62df6571777d94da24f7c7f29a197809f636a4106d78db20dc792643d1fd6c40`。

```sh
python3 -I -S -B tests/model_driven_delivery/suite_v9_1_1/build.py 原版9.1.zip 新的9.1.1.zip
```

补丁只更新测试套件的说明、评分、配置与自测。409 个用例的用户话术和 68 份内置附件保留。固定输出名的任务继续精确匹配。两轮编辑专项可单独从首次发布回执确定未指定的修订件名，随后检查每步输出、声明和归档。RM-C02 也采用第二轮模型实际发布的 DOCX 修订名，第一轮两个指定名仍然严格匹配。12 个普通定点编辑用例同时检查文件内声明、原件、回执和最终答复。

在解压得到的目录运行 `python3 -I -S -B run_model_suite.py check` 核对样本，并用 `python3 -I -S -B -m unittest discover -s tests` 执行验收器自测。真实模型运行另计。重建操作不会上传或更改 Google Drive 上的文件。
