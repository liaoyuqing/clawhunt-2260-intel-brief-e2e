# 实跑记录

本文件记录实际执行的命令与真实输出。本机没有容器运行时，整栈编排的执行发生在
CI，两侧分开写、不互相顶替：下面第 2 至第 4 节是本机实跑，第 7 节是 CI 实跑。

整条编排除 `.github/workflows/e2e.yml` 外还有单入口脚本 `scripts/run_e2e.sh`：
它按工作流同样的顺序串起构建、起栈、建库、迁移、套件、两道卡口与收栈，密钥缺失时现场铸造；
下面逐段记录的本机命令，是与该脚本相同的一组命令的手工分步。

## 1. 本机环境

| 项 | 值 |
| --- | --- |
| 操作系统 | Windows，PowerShell |
| Python | 3.11.9 |
| 数据库 | PostgreSQL 16.16 + pgvector 0.8.7（端口转发，库名走环境变量） |
| 对象存储 | 栈内 S3 兼容服务（MinIO 官方镜像已不可匿名取得，见 README 第 6 节）；本机设 `E2E_STORAGE_BACKEND=s3`，同一实现由 `conftest.py` 在会话内起 |
| 迁移目标库 | 第二个 PostgreSQL 16 库，经 `E2E_MIGRATION_URL` 传入 |
| 容器运行时 | 本机没有，故编排整栈只在 CI 执行；本机不跑整栈不写数字 |
| Playwright | 1.64.1，Chromium 已安装 |

本机跑的是同一份测试代码、同一个真实数据库客户端、同一个真实对象存储客户端（boto3），
区别只在中间件是本机进程而非容器；迁移目标库同样是真实 PostgreSQL 16。

## 2. 阶段一：迁移

```
python scripts/e2e_stages.py schema
SCHEMA_EXIT=0
{"stage": "schema", "elapsed_seconds": 0.71, "exit_code": 0}
```

迁移执行后库内的表：

```
alembic_version, app_user, audit_log, brief, brief_export, brief_item,
daily_reminder, fetch_attempt, intel_item, item_review, source_site
```

## 3. 阶段二：整套测试

```
python scripts/e2e_stages.py suite
50 passed in 99.80s (0:01:39)
SUITE_EXIT=0
{"stage": "suite", "elapsed_seconds": 106.0, "exit_code": 0}
```

本机这一次给了两条连接串：`E2E_DATABASE_URL` 指向主库，`E2E_MIGRATION_URL` 指向第二个
PostgreSQL 16 库（迁移用例要它），并设 `E2E_STORAGE_BACKEND=s3`。本机没有容器运行时，
对象存储由编排同一份实现在进程内起，不需要另起进程；导出文件经过 boto3 路径式寻址写进对象
存储，再从同一个后端读回来核对。迁移用例与三条对象存储用例这次都实跑，所以本机与 CI 一样是
50 条全跑、0 跳过。

## 4. 阶段三：耗时预算

```
python scripts/e2e_stages.py budget --limit 900
suite elapsed seconds: 106.0 (budget 900) -> ok
BUDGET_EXIT=0
```

三个阶段的墙钟总耗时约 110 秒，其中整套测试 106.0 秒，离 900 秒的上限仍有充足余量。

编排卡口在本机也验过三种情形（给一个临时目录当证据目录）：

```
stack elapsed seconds: 740 (budget 900) -> ok          UNDER_EXIT=0
stack elapsed seconds: 1200 (budget 900) -> over budget  OVER_EXIT=1
no stack duration record found                          MISSING_EXIT=2
```

未记录即失败（退出码 2），不当成通过。本机没有容器运行时，所以 740 与 1200 是造出来的
记录值，只验证判定逻辑；真实的墙钟数字来自 CI 第 7 节。

## 5. 用例分布

| 文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| tests/test_main_chain.py | 5 | 主链路、零条目与三条目两种边界、导出前置条件、按会员经理归并的当日报表 |
| tests/test_anomaly_chains.py | 4 | robots 禁止路径、跳内网被拦、无原文链接丢弃、自己核对后审批 403 |
| tests/test_expiry.py | 2 | 过期下线条目并剔除草稿、已发布简报保留快照 |
| tests/test_pages_e2e.py | 3 | 页面建来源、页面逐条核对、页面审批简报 |
| tests/test_object_store.py | 3 | 导出落对象存储、发布后从对象存储读回、无签名或密钥不符即拒 |
| tests/test_unit_policy.py | 12 | robots 分组选择与出站地址策略 |
| tests/test_budget_gate.py | 7 | 两道卡口本身：超预算拒、未记录也拒 |
| tests/test_smoke_app.py | 10 | 健康检查、元信息、时钟注入、请求身份令牌、弱令牌启动即拒（空/过短/已知默认三类） |
| tests/test_schema_migration.py | 2 | 迁移建表与审计列齐备 |

合计 50 个用例（本机 50 通过 0 跳过，共 99.80 秒，阶段记录 106.0 秒）。
令牌相关三条用例守的是"公开默认口令"这条：套件自己铸造每次运行的值，仓库里没有可用值，
应用对空值、短于 16 字符、以及 `suite-scoped-token`/`changeme` 这类已知默认值启动即退出。

## 6. 页面证据

运行期产物写在 `evidence/`（不入库，含原始日志文本）；入库的是其副本，
位于 `docs/checks/`，已经过 `scripts/sanitize_evidence.py` 处理，把日志引用的
出站地址替换为统一标记，避免把地址字面量带进公开仓库。

`docs/checks/` 内附六张页面截图：来源创建结果页、来源列表、核对队列、核对提交结果页、
简报待审批列表、简报审批结果页；另有 `report.html`、`junit.xml`、`stages.jsonl` 与
`stack-duration.txt`。**这批副本取自第 47 次 CI 运行**（HEAD `5e03d67`，见第 7 节），即编排内实跑
那一遍；本机那一遍的 50/0 读数在第 3、5 节，两者不混用。

## 7. CI 侧执行

工作流 `.github/workflows/e2e.yml` 在 ubuntu 上依次做：构建镜像、起整栈、建专用库、
跑迁移、跑套件、跑套件卡口、记墙钟、跑编排卡口、上传报告、收栈。卡口有两道，共用 15 分钟判据：
`budget --limit 900` 判套件（与第 3 节同源），`stack-budget --limit 900` 判整条编排的墙钟，
任一道超出即失败，所以起栈慢不会藏进套件跑得快里。

第 5 至 47 次运行中，除第 28、29 次（浏览器把单段主机名的 http 导航升级成 TLS，
修法见第 8 节）与第 45、46 次（对象存储镜像已不可匿名拉取、应用库漏迁移，见第 9 节）外均通过。
第 47 次运行（`https://github.com/liaoyuqing/clawhunt-2260-intel-brief-e2e/actions/runs/47784827639`，HEAD `5e03d67`，50 个用例）记录：

```
STEP 3  mint the run-scoped secrets               success    0s
STEP 6  build the images                          success   96s
STEP 7  start the dependencies                    success   23s
STEP 8  create the dedicated schema database      success    1s
STEP 9  apply the migration                       success    3s
STEP 10 apply the application migration           success    1s
STEP 11 run the end to end suite                  success    9s
STEP 12 enforce the budget on the suite           success    2s
STEP 13 record the wall clock total               success    0s
STEP 14 enforce the budget on the orchestration   success    1s
STEP 15 upload the run report                     success    1s
STEP 17 stop the stack                            success    1s
50 passed in 6.03s
suite elapsed seconds: 7.85 (budget 900) -> ok
stack elapsed seconds: 135 (budget 900) -> ok
{"stage": "schema", "elapsed_seconds": 1.05, "exit_code": 0}
{"stage": "suite", "elapsed_seconds": 7.85, "exit_code": 0}
```

作业 143 秒、整次运行 146 秒，都远低于 15 分钟；套件卡口 7.85 秒、编排卡口 135 秒，两道都过。
编排卡口的判据是墙钟 135 秒对 900 秒，镜像构建 96 秒也被它兜住，不是被剔除。
起栈一步带 `--wait`，日志里九个容器（含被测应用）全部报到 Healthy，没有 traceback、
没有容器重启——套件能过不是因为它在进程内自起应用而绕开了编排。

CI 侧 JUnit 里 50 条用例合计 5.934 秒，三个页面用例分别 1.107 / 0.329 / 0.352 秒，
与上表的套件阶段一致。

页面用例在这一版里访问的是编排里的应用容器本身（地址是带点的别名 `app.intelbrief`），
不是进程内实例；第 28、29 次运行暴露了 Chromium 对单段主机名强制升级 HTTPS 的行为，
正是靠这条别名修好的。
本机没有容器运行时，所以 `docker compose build` 与起整栈只在本机做过配置校验，
真实执行在 CI，上面的分步耗时就是它的实测值。

## 8. 页面用例为什么走带点的别名

第 28、29 次运行里 46 条接口用例全过，只有三个页面用例失败，报的是
`net::ERR_SSL_PROTOCOL_ERROR`。用一段独立探针复现后确认：Chromium 会把指向
单段主机名（compose 里的服务名 `app` 就是单段的）的 `http://` 导航升级成 TLS，
而应用明文端口不认 TLS，于是握手失败。同一个服务器用点分地址或带点的主机名访问就正常。

修法不是放宽用例，而是让浏览器换一个名字进同一个容器：`app` 服务在编排网络里多挂一个
别名 `app.intelbrief`，`e2e-tests` 的 `APP_UNDER_TEST_URL` 用这个带点的名字，
其余客户端照旧用短服务名。这样页面用例仍然驱动的是编排里那个应用容器，不是进程内实例。

## 9. 第 45、46 次运行为什么失败，怎么修的

两次都是编排层面的问题，套件本身没坏，但两次都让整条运行变红，记录在这里而不是藏在历史里。

第 45 次（HEAD `cb95886`）：起栈一步 0 秒失败，日志原文是
`failed to resolve reference "quay.io/minio/minio:latest": ... 401 Unauthorized`。
MinIO 官方镜像已经不能匿名取得（quay 对匿名拉取返回 401，官方二进制站 dl.min.io 返回 410），
所以这一版把对象存储换回仓内的 S3 兼容实现，应用侧仍是 boto3 路径式寻址、服务端按 SigV4
重算签名；替换理由与换回 MinIO 的方法写在 README 第 6 节。

第 46 次（HEAD `c6cb4b6`）：50 条里 47 条通过，三个页面用例在 setup 阶段报
`relation "app_user" does not exist`。原因是这一版把建表收归迁移之后，工作流只迁移了套件用的
专用库，漏了被测应用自己的库——应用启动不再建表，于是它查不到任何表。修法是加一步
`docker compose run --rm --no-deps app alembic upgrade head`，让应用库和套件库到同一版次；
第 47 次运行里这一步 1 秒通过，三个页面用例随之恢复。

这两次失败也说明卡口不是摆设：起栈失败、页面用例失败都会让整条运行变红，不会因为套件其余
用例通过而被放过。
