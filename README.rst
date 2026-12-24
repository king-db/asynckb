.. Modified for asynckb:
   independent distribution and KingbaseES compatibility.

asynckb：KingbaseES Python 异步驱动
==========================================

``asynckb`` 通过 asyncio 连接 KingbaseES（KES）的 MySQL、Oracle 和 SQL Server
兼容模式实例。驱动直接实现数据库协议，提供预处理语句、类型编解码、事务、游标和连接池，
无需安装 ``libkci``。使用 SQLAlchemy 2.0 的应用可以通过同一个异步方言访问这三种模式。

`项目源码 <https://github.com/king-db/asynckb>`_ · `v1.0.0 发布包 <https://github.com/king-db/asynckb/releases/tag/v1.0.0>`_ · `更新记录 <https://github.com/king-db/asynckb/blob/main/CHANGELOG.md>`_

安装发布包
--------------------

发布包适用于标准 CPython 3.9 至 3.14，支持 Linux x86_64（glibc 2.17 及以上）
和 Windows AMD64。建议在源码目录外创建并激活虚拟环境。
下载与解释器及平台匹配的 wheel，放入当前目录下的 ``wheels`` 文件夹。
例如，``cp310`` 对应 CPython 3.10，``win_amd64`` 对应 64 位 Windows。

安装驱动时，请将下方文件名替换为实际下载的文件名。

.. code-block:: console

    python -m pip install --upgrade pip
    python -m pip install "./wheels/asynckb-1.0.0-cp310-cp310-win_amd64.whl"

使用 SQLAlchemy 时，在文件名后加上 ``[sqlalchemy]``。方言已随驱动提供，
pip 会安装 SQLAlchemy 2.0 的 asyncio 支持和 greenlet。
需要数据库迁移时，可改用 ``[alembic]``，同时安装 Alembic。

.. code-block:: console

    python -m pip install "./wheels/asynckb-1.0.0-cp310-cp310-win_amd64.whl[sqlalchemy]"

离线环境请下载对应平台和 Python 版本的依赖包，按 ``SHA256SUMS`` 校验文件，
将驱动和依赖的所有 wheel 放在 ``wheels`` 下。以下命令离线安装驱动及 SQLAlchemy。

.. code-block:: console

    python -m pip install --no-index --find-links=./wheels "asynckb[sqlalchemy]==1.0.0"

如果所用的 Python 包索引已提供此版本，也可以按需选择一条命令安装。

.. code-block:: console

    python -m pip install asynckb
    python -m pip install "asynckb[sqlalchemy]"
    python -m pip install "asynckb[alembic]"

安装后检查依赖、版本和实际加载路径。

.. code-block:: console

    python -m pip check
    python -c "import asynckb; print(asynckb.__version__, asynckb.__file__)"

从源码编译
--------------------

在包含 ``setup.py`` 和 ``pyproject.toml`` 的源码根目录操作。
Ubuntu 使用系统默认 Python 时，可按以下步骤安装编译器和 Python 开发头文件。
使用其他版本时，请将开发包和虚拟环境工具换成匹配的版本，如 ``python3.10-dev``
和 ``python3.10-venv``。

.. code-block:: bash

    sudo apt update
    sudo apt install build-essential python3-dev python3-venv
    python3 -m venv .venv
    source .venv/bin/activate

Windows AMD64 需要 64 位 CPython 和 Visual Studio Build Tools。
安装时勾选“使用 C++ 的桌面开发”和 Windows SDK。以 Python 3.10 为例，在 PowerShell 中执行以下命令。

.. code-block:: powershell

    py -3.10 -m venv .venv
    .\.venv\Scripts\Activate.ps1

在任一平台激活虚拟环境后，运行以下命令构建本机 wheel。

.. code-block:: console

    python -m pip install --upgrade pip
    python -m pip wheel --no-deps --wheel-dir dist/local .

pip 在隔离环境安装 setuptools、packaging 和 Cython，编译 protocol、record 和 pgproto 扩展。
生成的 wheel 位于 ``dist/local``，安装方法与发布包相同。开发和运行源码测试时，使用可编辑安装，
确保源码目录下能加载编译扩展。

.. code-block:: console

    python -m pip install -e ".[alembic]" pytest "pytest-asyncio>=0.23"
    python -m pytest tests/kes -m unit -q

使用驱动连接 KES
-------------------------

将主机、端口、用户名和库名改成实际值。驱动认证成功后执行 ``SHOW DATABASE_MODE``，
通过 ``get_kes_mode()`` 可读取识别结果。以下示例连接 MySQL 模式时输出 ``mysql 1``。

.. code-block:: python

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

可在连接时传入 ``kes_mode="mysql"``、``kes_mode="oracle"`` 或 ``kes_mode="sqlserver"``
校验实例的实际模式。该参数不会切换服务器模式。

使用 SQLAlchemy 2.0
----------------------------

安装 ``[sqlalchemy]`` 或 ``[alembic]`` 后，三种兼容模式统一使用
``kingbase+asynckb://user:password@host:port/database``。方言根据首个连接的实际模式
选择 SQL 编译器和反射逻辑。一个 Engine 只接受同一模式的连接，访问多个模式请分别创建 Engine。

以下示例用 ``URL.create()`` 传入原始密码，避免手动转义特殊字符。查询成功时输出 ``1``。

.. code-block:: python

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

连接真实数据库运行测试
----------------------------------

测试位于源码的 ``tests/kes`` 目录。先按“从源码编译”完成可编辑安装，再在源码根目录执行。
请使用独立测试库，账号需有创建和删除表、模式、函数及存储过程等对象的权限。
实库用例默认关闭 TLS，请仅在可信测试环境中运行。

在 Bash 中只测试一个模式时，仅需提供该模式的连接参数。例如，以下命令依次运行连接初始化、
SQLAlchemy 方言和该模式全部适用用例。

.. code-block:: bash

    read -rsp "MySQL 模式密码: " ASYNCKB_KES_MYSQL_PASSWORD
    export ASYNCKB_KES_MYSQL_PASSWORD
    ./run_kes_tests.sh connection --kes-mode mysql -q
    ./run_kes_tests.sh sqlalchemy --kes-mode mysql -q
    ./run_kes_tests.sh all --kes-mode mysql -q

``--kes-mode`` 优先于 ``ASYNCKB_KES_MODE``，默认值为 ``all``。
选择单个模式时，其他模式的实库用例和跨模式用例会被排除。
三个模式的默认端口和专用密码变量如下。

* ``mysql`` 使用 54321 和 ``ASYNCKB_KES_MYSQL_PASSWORD``。
* ``oracle`` 使用 54322 和 ``ASYNCKB_KES_ORACLE_PASSWORD``。
* ``sqlserver`` 使用 54323 和 ``ASYNCKB_KES_SQLSERVER_PASSWORD``。

每个模式都可独立设置 ``HOST``、``PORT``、``USER``、``PASSWORD`` 和 ``DATABASE``。
每项依次取非空的 ``ASYNCKB_KES_<模式>_<字段>``、通用的 ``ASYNCKB_KES_<字段>`` 和默认值。
默认主机为 ``127.0.0.1``，用户为 ``system``，库名为 ``test``，密码必须提供。
完整示例见源码中的 ``tests/kes/kes-test.env.example``。

例如在新的 Bash 会话中，让 MySQL 和 SQL Server 共用密码，并为 Oracle 单独指定账号和密码。
请替换示例账号，按实际环境设置其他参数。

.. code-block:: bash

    read -rsp "通用密码: " ASYNCKB_KES_PASSWORD
    export ASYNCKB_KES_PASSWORD
    export ASYNCKB_KES_ORACLE_USER=oracle_tester
    read -rsp "Oracle 模式密码: " ASYNCKB_KES_ORACLE_PASSWORD
    export ASYNCKB_KES_ORACLE_PASSWORD
    ./run_kes_tests.sh all --kes-mode all -q

脚本还支持 ``protocol``、``types``、``execution`` 和 ``pool`` 分组。
``unit`` 分组和 ``--collect-only`` 无需密码。需要修改认证配置或启动独立实例的用例默认跳过，
可加 ``-rs`` 查看跳过原因。没有 Bash 时，设置相同的环境变量后直接使用 pytest。

.. code-block:: console

    python -m pytest tests/kes --kes-mode mysql --kes-require password -q
    python -m pytest tests/kes/sqlalchemy_dialect --kes-mode mysql --kes-require password -q

连接服务文件
--------------------

服务文件也可声明兼容模式。下面的示例用于本地测试。

.. code-block:: ini

    [kes]
    host=127.0.0.1
    port=54321
    user=system
    dbname=test
    sslmode=disable
    kes_mode=mysql

可以调用 ``asynckb.connect(service="kes", servicefile="/path/to/pg_service.conf")``
或设置 ``PGSERVICE`` 和 ``PGSERVICEFILE``。显式传入的 ``kes_mode`` 优先于服务文件中的值。

参数占位符
--------------------

所有模式都支持 ``$1``、``$2`` 等位置参数，也可使用下列对应模式的写法。
驱动在预处理前转换占位符，通过协议 Bind 消息单独传递参数值。

.. code-block:: python

    # 在已建立连接的异步函数中，按实际模式选择一行
    await con.fetchval("SELECT CAST(? AS INT)", 42)                 # MySQL
    await con.fetchval("SELECT CAST(:value AS INT) FROM dual", 42)  # Oracle
    await con.fetchval("SELECT CAST(@value AS INT)", 42)            # SQL Server

* 参数按位置传入。即使使用命名占位符，也请按顺序传值。
  Oracle 的 ``:1`` 等数字占位符保留原编号，命名占位符使用未占用的编号。
  Oracle 和 SQL Server 的参数名区分大小写，完全同名时复用同一个参数。
* MySQL 同一条语句中不能混用 ``?`` 和 ``$n``。参数化查询用 ``??`` 表示字面问号运算符，
  ``?|`` 和 ``?&`` 保持原样。服务器无法推断类型时可能将参数识别为文本，可显式使用 ``CAST($1 AS INT)``。
* 字符串、带引号的标识符和注释保持原样。SQL Server 的局部变量、``@@`` 变量和
  ``EXEC`` 参数标签也会保留。参数化 ``DECLARE`` 批处理及 ``EXEC`` 命名赋值仍受服务器限制。
* 转换适用于 ``fetch*()``、``prepare()``、游标和批量绑定。已预处理的语句直接复用，
  不带参数的 ``execute(sql)`` 原样发送 SQL。

SQLAlchemy 方言与兼容性
----------------------------------

方言实现位于 ``asynckb/dialects/sqlalchemy.py``，保留 ``asynckb.sa_dialect`` 兼容导入路径。
单独使用驱动无需安装 SQLAlchemy。方言支持表、视图、列、主键、外键、唯一约束、检查约束和索引的反射。

可通过 URL 指定连接选项。例如，下面的本地测试配置关闭 TLS 协商和 SQLAlchemy 预处理语句缓存，
并将命令超时设为 5 秒。

.. code-block:: text

    kingbase+asynckb://user:password@host:port/database?sslmode=disable&prepared_statement_cache_size=0&command_timeout=5

重复指定 ``host=地址:端口`` 可配置多个候选主机。方言会转换缓存大小、超时等数值以及 ``direct_tls`` 布尔值。

三种兼容模式均已验证文本、CSV 和二进制 COPY、LISTEN/NOTIFY、预处理语句、游标、事务、
取消操作、连接池和动态类型编解码。单结果集查询接口遇到多个结果集时会抛出
``UnsupportedClientFeatureError``。驱动只转换参数占位符，应用需按实例模式编写 SQL，
包括字符串拼接和 DDL 事务处理。

* **MySQL** 支持 MySQL 标识符引用、``AUTO_INCREMENT``、``LIMIT/OFFSET``、
  ``ON DUPLICATE KEY UPDATE``、字符串拼接、``LAST_INSERT_ID()`` 和 KES 目录反射。
* **Oracle** 使用 SQLAlchemy 的 Oracle 编译器，支持标识列、计算列、序列、流式结果、
  注释反射和增删改语句的 ``RETURNING``。KES 直接返回行，省略 ``INTO``。
  批量 ``RETURNING`` 使用 ``PreparedStatement.fetchmany()``，驱动不提供 Oracle 风格的 OUT 绑定变量。
  已验证的实例支持字面量 ``CALL``，但拒绝扩展协议绑定的 ``CALL`` 参数。
  该实例没有 ``VARBINARY``，二进制数据可用 ``BLOB`` 或 ``BYTEA``。
* **SQL Server** 支持标识列、流式结果、增删改语句的 ``RETURNING``、嵌套事务、
  原生注释和 KES 目录反射。已验证的 V009R001C010 实例不支持计算列语法。

使用文本协议编解码的 KES 兼容类型调用 ``set_builtin_type_codec()`` 时，必须指定
``format='text'``。直接套用 PostgreSQL 二进制编解码可能导致时间戳偏移或 JSON 数据出现额外标记。
需要自定义 Python 类型转换时请使用 ``set_type_codec()``。

构建发布矩阵
--------------------

在 main 分支手动运行 Release 工作流并关闭 ARM64 选项，可由 cibuildwheel 为 Linux 和 Windows
构建、安装并测试 12 个 wheel。手动运行不会发布版本。驱动及校验文件位于 ``release-assets``，
各平台离线依赖包位于 ``offline-ubuntu-latest`` 和 ``offline-windows-latest``。
构建参数见 ``pyproject.toml`` 和 Release 工作流。

许可证
--------------------

项目采用 Apache License 2.0。组件许可及归属信息见
`LICENSE <https://github.com/king-db/asynckb/blob/main/LICENSE>`_ 和
`NOTICE <https://github.com/king-db/asynckb/blob/main/NOTICE>`_。
