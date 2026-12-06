# 实跑记录

本文件记录实际执行的命令与真实输出。本机没有容器运行时，整栈编排的执行发生在
CI，两侧分开写、不互相顶替：下面第 2 至第 4 节是本机实跑，第 7 节是 CI 实跑。

## 1. 本机环境

| 项 | 值 |
| --- | --- |
| 操作系统 | Windows，PowerShell |
| Python | 3.11.9 |
| 数据库 | PostgreSQL 16.16 + pgvector 0.8.7（端口转发，库名走环境变量） |
| 对象存储 | 栈内 S3 兼容服务，本机以同一份代码起在本地端口 |
| 容器运行时 | 本机没有，故编排整栈只在 CI 执行；本机不跑整栈不写数字 |
| Playwright | 1.64.1，Chromium 已安装 |

本机跑的是同一份测试代码，同一个真实数据库客户端、同一个真实对象存储客户端，
区别只在中间件是本机进程而非容器。

## 2. 阶段一：迁移

```
python scripts/e2e_stages.py schema
SCHEMA_EXIT=0
{"stage": "schema", "elapsed_seconds": 1.53, "exit_code": 0}
```

迁移执行后库内的表：

```
alembic_version, app_user, audit_log, brief, brief_export, brief_item,
daily_reminder, fetch_attempt, intel_item, item_review, source_site
```

## 3. 阶段二：整套测试

```
python scripts/e2e_stages.py suite
45 passed in 96.90s (0:01:36)
SUITE_EXIT=0
{"stage": "suite", "elapsed_seconds": 101.39, "exit_code": 0}
```

对象存储三个用例这次是真跑，不是跳过：导出文件经过 boto3 路径式寻址写进对象存储，
再从同一个后端读回来核对；无签名或被伪造密钥签名过的请求一律 403，也有一条用例守着。

## 4. 阶段三：耗时预算

```
python scripts/e2e_stages.py budget --limit 900
suite elapsed seconds: 101.39 (budget 900) -> ok
BUDGET_EXIT=0
```

三个阶段的墙钟总耗时约 105 秒，其中整套测试 101.39 秒，离 900 秒的上限仍有一个数量级的余量。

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
| tests/test_smoke_app.py | 7 | 健康检查、元信息、时钟注入、请求身份令牌、令牌未配置即拒服 |
| tests/test_schema_migration.py | 2 | 迁移建表与审计列齐备 |

合计 45 个用例，全通过（本机那次运行 96.90 秒，阶段记录 101.39 秒）。

## 6. 页面证据

运行期产物写在 `evidence/`（不入库，含原始日志文本）；入库的是其副本，
位于 `docs/checks/`，已经过 `scripts/sanitize_evidence.py` 处理，把日志引用的
出站地址替换为统一标记，避免把地址字面量带进公开仓库。

`docs/checks/` 内附六张页面截图：来源创建结果页、来源列表、核对队列、核对提交结果页、
简报待审批列表、简报审批结果页。HTML 报告为 `docs/checks/report.html`，JUnit 为
`docs/checks/junit.xml`。

## 7. CI 侧执行

工作流 `.github/workflows/e2e.yml` 在 ubuntu 上依次做：构建镜像、起整栈、建专用库、
跑迁移、跑套件、跑套件卡口、记墙钟、跑编排卡口、上传报告、收栈。卡口有两道，共用 15 分钟判据：
`budget --limit 900` 判套件（与第 3 节同源），`stack-budget --limit 900` 判整条编排的墙钟，
任一道超出即失败，所以起栈慢不会藏进套件跑得快里。

第 5 至 19 次运行均通过。第 19 次运行（`https://github.com/liaoyuqing/clawhunt-2260-intel-brief-e2e/actions/runs/47692125257`，HEAD `44b9cad`，45 个用例）记录：

```
STEP 5  build the images                          success  110s
STEP 6  start the dependencies                    success   24s
STEP 7  create the dedicated schema database      success    0s
STEP 8  apply the migration                       success    3s
STEP 9  run the end to end suite                  success    9s
STEP 10 enforce the budget on the suite           success    2s
STEP 11 record the wall clock total               success    0s
STEP 12 enforce the budget on the orchestration   success    1s
STEP 13 upload the run report                     success    2s
STEP 15 stop the stack                            success    1s
45 passed in 6.27s
suite elapsed seconds: 7.87 (budget 900) -> ok
stack elapsed seconds: 148 (budget 900) -> ok
{"stage": "schema", "elapsed_seconds": 0.72, "exit_code": 0}
{"stage": "suite", "elapsed_seconds": 7.87, "exit_code": 0}
```

作业 156 秒、整次运行 160 秒，都远低于 15 分钟；套件卡口 7.87 秒、编排卡口 148 秒，两道都过。
编排卡口的判据是墙钟 148 秒对 900 秒，镜像构建 110 秒也被它兜住，不是被剔除。
起栈一步带 `--wait`，日志里九个容器（含被测应用）逐个报到 Healthy，没有 traceback、
没有容器重启——套件能过不是因为它在进程内自起应用而绕开了编排。

CI 侧 JUnit 里 45 条用例合计 6.17 秒，三个页面用例分别 1.142 / 0.330 / 0.362 秒，
与上表的套件阶段一致。

第 16 次运行（`47684090175`，HEAD `23d0139`，当时 43 个用例）同样通过，用作交叉印证：
作业 132 秒、整次 135 秒、套件 5.99 秒（`43 passed in 4.63s`）、堆栈 119 秒。
两次的差别只在镜像构建耗时（110 秒对 92 秒），说明耗时数字在不同构建间稳定。
本机没有容器运行时，所以 `docker compose build` 与起整栈只在本机做过配置校验，
真实执行在 CI，上面的分步耗时就是它的实测值。
