# 来源和授权

本题的任务说明、业务规则、基线、参考实现、测试、变异体和里程碑为本次任务从零编写的原创内容，使用 AI 辅助创作。工程按商户对账、日切、核销与阶梯计费场景独立构造。没有从既有产品或开源支付系统移除实现来制作题目。容器的非特权用户和只读挂载设计采用通用 Docker 实践。验证日志来自本次本地 Docker 运行，包括相关工具的标准输出与版本标识。

## 账务样本

交易和商户数据 100% 原创合成，按脱敏交付要求设计。workspace/dataset_generator.py 使用局部伪随机生成器、固定起始日期、抽象渠道名和合成订单编号，默认种子 20261226。测试另生成临时随机样本。全部费率、差额、账期、商户及流水均为虚构，不含真实生产数据、银行文件、个人隐私、有效凭证或支付网关。时区名称来自标准 IANA 数据库。

## 许可

根目录 LICENSE 对本项目原创代码、文档和生成的合成数据采用 MIT 许可。权利人在其享有权利的范围内，明确允许全球范围内免费复制、使用、清洗、标注、改写、加工、合并、制作衍生作品、再分发、再许可和商业使用，包括用于 AI 模型训练、微调、验证、评测及基准测试。分发副本或实质部分时保留版权与许可声明。第三方软件及其文本依各自许可证使用。项目不附带第三方软件包或镜像。

## 锁定的 Python 包

按构建时安装的 Linux CPython 3.11 包元数据、随包 LICENSE 和 requirements.lock 列出完整应用及测试依赖。各链接指向对应版本来源。安装后可通过 importlib.metadata.distribution(name).files 定位 dist-info 下的许可证全文。

| 来源 | 版本 | 关系 | SPDX |
|---|---|---|---|
| [annotated-types](https://pypi.org/project/annotated-types/0.7.0/) | 0.7.0 | 传递 | MIT |
| [anyio](https://pypi.org/project/anyio/4.8.0/) | 4.8.0 | 传递 | MIT |
| [certifi](https://pypi.org/project/certifi/2024.12.14/) | 2024.12.14 | 传递 | MPL-2.0 |
| [click](https://pypi.org/project/click/8.1.8/) | 8.1.8 | 传递 | BSD-3-Clause |
| [fastapi](https://pypi.org/project/fastapi/0.115.6/) | 0.115.6 | 直接 | MIT |
| [h11](https://pypi.org/project/h11/0.16.0/) | 0.16.0 | 传递 | MIT |
| [httpcore](https://pypi.org/project/httpcore/1.0.9/) | 1.0.9 | 传递 | BSD-3-Clause |
| [httpx](https://pypi.org/project/httpx/0.28.1/) | 0.28.1 | 直接 | BSD-3-Clause |
| [idna](https://pypi.org/project/idna/3.10/) | 3.10 | 传递 | BSD-3-Clause |
| [iniconfig](https://pypi.org/project/iniconfig/2.0.0/) | 2.0.0 | 传递 | MIT |
| [packaging](https://pypi.org/project/packaging/24.2/) | 24.2 | 传递 | Apache-2.0 OR BSD-2-Clause |
| [pluggy](https://pypi.org/project/pluggy/1.5.0/) | 1.5.0 | 传递 | MIT |
| [pydantic](https://pypi.org/project/pydantic/2.10.4/) | 2.10.4 | 直接 | MIT |
| [pydantic_core](https://pypi.org/project/pydantic_core/2.27.2/) | 2.27.2 | 传递 | MIT |
| [pytest](https://pypi.org/project/pytest/8.3.4/) | 8.3.4 | 直接 | MIT |
| [sniffio](https://pypi.org/project/sniffio/1.3.1/) | 1.3.1 | 传递 | MIT OR Apache-2.0 |
| [starlette](https://pypi.org/project/starlette/0.41.3/) | 0.41.3 | 传递 | BSD-3-Clause |
| [typing_extensions](https://pypi.org/project/typing_extensions/4.12.2/) | 4.12.2 | 传递 | PSF-2.0 |
| [uvicorn](https://pypi.org/project/uvicorn/0.34.0/) | 0.34.0 | 直接 | BSD-3-Clause |

typing_extensions 的随包许可证为包含 PSF、BeOpen、CNRI、CWI 条款的 Python 许可，另含 Python 文档示例的 0BSD 声明。

## 构建及验证工具

- [Python 官方镜像](https://hub.docker.com/_/python) `3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5` 使用 [CPython](https://www.python.org/downloads/release/python-31111/) 和 Debian Bookworm。解释器许可为 Python-2.0。镜像自带 pip、setuptools、wheel，为基础工具，不属于应用依赖锁。
- [Debian bash](https://packages.debian.org/bookworm/bash) 主程序采用 GPL-3.0-or-later，[SQLite](https://www.sqlite.org/copyright.html) 核心为公有领域，[tzdata](https://www.iana.org/time-zones) 以 IANA 数据为主。发行包内各组件的具体声明见镜像 /usr/share/doc/<package>/copyright。
- 宿主机报告 token 计数仅使用 Python 标准库 `re` 的确定性分词（`regex_word_punct_v1`），无第三方分词器依赖。
