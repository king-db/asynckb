# asynckb

asynckb 是面向 KingbaseES 的 Python 异步驱动。应用通过 asyncio 连接 MySQL、Oracle 和 SQL Server 兼容模式的 KES 实例。驱动使用 Cython 编译协议和编解码扩展。

## 安装发布包

标准 CPython 3.9 至 3.14 支持 Linux x86_64（glibc 2.17 及以上）和 Windows AMD64。选择与解释器和平台匹配的 wheel，在虚拟环境中执行以下命令。请将示例文件名替换为实际文件名。

```console
python -m pip install "./asynckb-1.0.0-cp310-cp310-win_amd64.whl"
python -m pip check
```

使用 SQLAlchemy 时，在文件名后加上 `[sqlalchemy]`，例如 `"./asynckb-1.0.0-cp310-cp310-win_amd64.whl[sqlalchemy]"`。方言已包含在驱动包中，pip 会安装 SQLAlchemy 2.0 和 greenlet。

## 本地编译与测试

在源码根目录执行。以下示例使用 Ubuntu 自带的 Python，其他环境见[完整构建说明](README.rst)。

```bash
sudo apt update
sudo apt install build-essential python3-dev python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip wheel --no-deps --wheel-dir dist/local .
```

pip 在隔离环境安装构建依赖，编译扩展后将当前平台的 wheel 写入 `dist/local`。开发时可在源码目录执行可编辑安装并运行无需数据库的测试。

```bash
python -m pip install -e ".[alembic]" pytest "pytest-asyncio>=0.23"
python -m pytest tests/kes -m unit -q
python -m pytest tests/performance -q
```

## 使用 asynckb 连接 KES

将主机、端口、用户名和库名改为目标实例的实际值。驱动在认证后执行 `SHOW DATABASE_MODE`，自动识别兼容模式。以下示例连接 MySQL 模式时输出 `mysql 1`。

```python
import asyncio
from getpass import getpass

import asynckb


async def main():
    con = await asynckb.connect(
        host="127.0.0.1", port=54321, database="test",
        user="system", password=getpass("KES 密码: "),
    )
    try:
        mode = con.get_kes_mode()
        sql = "SELECT 1 FROM dual" if mode == "oracle" else "SELECT 1"
        print(mode, await con.fetchval(sql))
    finally:
        await con.close()


asyncio.run(main())
```

可选参数 `kes_mode="mysql"`、`"oracle"` 或 `"sqlserver"` 用于校验目标实例的模式。它不会切换数据库模式。请使用目标模式支持的 SQL。

## 使用 SQLAlchemy 2.0

安装上面的 `[sqlalchemy]` 扩展后，三种模式都使用 `kingbase+asynckb` 异步方言。它根据首个连接识别的模式选择 SQL 编译和表结构反射逻辑。每个 Engine 只连接一种模式，访问不同模式时请分别创建 Engine。

```python
import asyncio
from getpass import getpass

from sqlalchemy import URL, literal, select
from sqlalchemy.ext.asyncio import create_async_engine


async def main():
    url = URL.create(
        "kingbase+asynckb", host="127.0.0.1", port=54321,
        database="test", username="system", password=getpass("KES 密码: "),
    )
    engine = create_async_engine(url)
    try:
        async with engine.connect() as con:
            print(await con.scalar(select(literal(1))))
    finally:
        await engine.dispose()


asyncio.run(main())
```

`URL.create()` 接受原始密码，包括 `@`、`/` 等字符。示例使用 SQLAlchemy 的 `select()` 查询，正常输出 `1`。需要 Alembic 迁移支持时，安装 `[alembic]` 扩展。

## 连接真实 KES 实例运行测试

先完成上面的可编辑安装。在源码根目录使用 Bash 运行 `./run_kes_tests.sh <分组> --kes-mode <模式>`。请使用独立测试库，测试账号需能创建和删除表、模式、函数及存储过程等对象。测试默认关闭 TLS，请在可信测试环境中运行。

### 只测一个模式

例如本地只有 MySQL 模式的 KES 时，按提示输入该实例的密码即可。以下命令依次运行驱动连接测试、SQLAlchemy 方言测试和该模式的全部适用用例。

```bash
read -rsp "MySQL 模式密码: " ASYNCKB_KES_MYSQL_PASSWORD
export ASYNCKB_KES_MYSQL_PASSWORD
./run_kes_tests.sh connection --kes-mode mysql -q
./run_kes_tests.sh sqlalchemy --kes-mode mysql -q
./run_kes_tests.sh all --kes-mode mysql -q
```

| 模式参数 | 默认端口 | 专用密码变量 |
| --- | --- | --- |
| `mysql` | 54321 | `ASYNCKB_KES_MYSQL_PASSWORD` |
| `oracle` | 54322 | `ASYNCKB_KES_ORACLE_PASSWORD` |
| `sqlserver` | 54323 | `ASYNCKB_KES_SQLSERVER_PASSWORD` |

`--kes-mode` 优先于环境变量 `ASYNCKB_KES_MODE`，默认值为 `all`。单模式只读取该实例的连接配置，排除其他模式的实库用例和需要跨模式连接的测试。离线单元测试仍可运行。

### 多个实例使用不同的连接参数

每项配置依次使用非空的模式专用变量、通用变量和默认值。通用变量以 `ASYNCKB_KES_` 开头，后接 `HOST`、`PORT`、`USER`、`PASSWORD` 或 `DATABASE`。默认主机为 `127.0.0.1`，用户为 `system`，库名为 `test`，密码必须提供。

例如 MySQL 和 SQL Server 共用密码，Oracle 使用单独的主机、端口、账号、密码和库名。在新的 Bash 会话中按实际环境修改以下值。

```bash
read -rsp "通用密码: " ASYNCKB_KES_PASSWORD
export ASYNCKB_KES_PASSWORD
export ASYNCKB_KES_ORACLE_HOST=127.0.0.1
export ASYNCKB_KES_ORACLE_PORT=54322
export ASYNCKB_KES_ORACLE_USER=oracle_tester
export ASYNCKB_KES_ORACLE_DATABASE=oracle_test
read -rsp "Oracle 模式密码: " ASYNCKB_KES_ORACLE_PASSWORD
export ASYNCKB_KES_ORACLE_PASSWORD
./run_kes_tests.sh all --kes-mode all -q
```

也可参考 [环境变量模板](tests/kes/kes-test.env.example) 在仓库外保存本地配置。请勿提交密码。

| 测试分组 | 覆盖内容 |
| --- | --- |
| `unit` | 无需数据库的单元测试 |
| `connection`、`protocol` | 连接初始化、协议与异步行为 |
| `types`、`execution`、`pool` | 类型编解码、语句执行与事务及存储过程、连接池 |
| `sqlalchemy` | 异步方言、类型映射、反射、事务及 Alembic |
| `all` | 所有分组及其他回归用例，默认跳过需单独配置的认证测试 |

加 `--collect-only -q` 可在不提供密码的情况下查看用例。加 `-rs` 可查看跳过原因。没有 Bash 时，设置相同环境变量后可直接执行 `python -m pytest tests/kes --kes-mode mysql --kes-require password -q`。
