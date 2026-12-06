# 实跑记录

本文件记录交付时在本机实际执行的命令与真实输出，未在本机执行过的步骤明确标注。

## 1. 环境

| 项 | 值 |
| --- | --- |
| 操作系统 | Windows，PowerShell |
| Python | 3.11.9 |
| 数据库 | PostgreSQL 16.16 + pgvector 0.8.7（本机端口转发，库名见环境变量） |
| 容器运行时 | 本机无 docker 也无可用的 podman，因此编排文件只做静态校验，整栈运行交给 CI |
| Playwright | 1.64.1，Chromium 已安装 |

## 2. 阶段一：迁移

```
python scripts/e2e_stages.py schema
SCHEMA_EXIT=0
{"stage": "schema", "elapsed_seconds": 1.92, "exit_code": 0}
```

迁移执行后 public schema 内的表：

```
alembic_version, app_user, audit_log, brief, brief_export, brief_item,
daily_reminder, fetch_attempt, intel_item, item_review, source_site
```

## 3. 阶段二：整套测试

```
python scripts/e2e_stages.py suite
31 passed, 3 warnings in 70.31s
SUITE_EXIT=0
{"stage": "suite", "elapsed_seconds": 73.96, "exit_code": 0}
```

## 4. 阶段三：耗时预算

```
python scripts/e2e_stages.py budget
suite elapsed seconds: 73.96 (budget 900) -> ok
BUDGET_EXIT=0
```

三个阶段的墙钟总耗时 77.1 秒。

## 5. 用例分布

| 文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| tests/test_main_chain.py | 3 | 主链路、导出前置条件、按会员经理归并的当日报表 |
| tests/test_anomaly_chains.py | 4 | robots 禁止路径、跳内网被拦、无原文链接丢弃、自己核对后审批 403 |
| tests/test_expiry.py | 2 | 过期下线条目并剔除草稿、已发布简报保留快照 |
| tests/test_pages_e2e.py | 3 | 页面建来源、页面逐条核对、页面审批简报 |
| tests/test_unit_policy.py | 12 | robots 分组选择与出站地址策略 |
| tests/test_smoke_app.py | 5 | 健康检查、元信息、时钟注入等 |
| tests/test_schema_migration.py | 2 | 迁移建表与审计列齐备 |

## 6. 页面证据

运行期产物写在 `evidence/`（不入库，含原始日志文本）；入库的是其副本，
位于 `docs/checks/`，已经过 `scripts/sanitize_evidence.py` 处理，把日志引用的
出站地址替换为统一标记，避免把地址字面量带进公开仓库。


`docs/checks/` 内附六张页面截图：来源创建结果页、来源列表、核对队列、核对提交结果页、
简报待审批列表、简报审批结果页。HTML 报告为 `docs/checks/report.html`，JUnit 为
`docs/checks/junit.xml`。

## 7. 未在本机执行的步骤

以下步骤需要容器运行时，本机没有，因此只做了配置校验，实际执行发生在 CI：

- `docker compose build`
- `docker compose up -d db redis minio minio-init ...`
- `docker compose run --rm e2e-tests ...`

工作流 `.github/workflows/e2e.yml` 里这三步的顺序与本地阶段脚本一致，
耗时卡口 `budget --limit 900` 也在工作流内执行。CI 侧耗时未实测，故不在本文件给数字。
