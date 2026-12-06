# 会员空间平台 · 情报简报全链路端到端测试

本仓库是被测应用的最小可运行实现、六类桩服务、端到端测试套件与 CI 编排的组合交付。
被测对象是"情报简报"这条业务链路：新建来源 → 试抓与调度抓取 → 条目加工入核对队列 →
逐条核对 → 主管审批 → 会员经理当日提醒 → 周一简报草稿 → 简报审批 → 导出员工版与对外版。

## 1. 交付边界

| 层 | 本仓库提供 | 说明 |
| --- | --- | --- |
| 被测应用 | `app/` 下的 FastAPI 服务 | 覆盖链路所需的最小业务实现，非完整产品 |
| 数据层 | PostgreSQL 16（pgvector 镜像）、Redis 7、S3 兼容对象存储 | 由 `docker-compose.yml` 编排 |
| 外部系统 | 五个桩服务：虚构来源站点、模型网关、CRM（10 家虚构会员企业）、站内通知、S3 兼容对象存储 | 未来对接真实系统时替换对应 `*_BASE_URL` 与 `S3_*` |
| 测试 | `tests/` 31 个用例，含 3 个浏览器页面用例 | 页面用例由 Playwright 驱动 Chromium |
| CI | `.github/workflows/e2e.yml` | 起栈、跑迁移、跑套件、校验耗时预算、留档 |

## 2. 目录结构

```
app/                  被测应用
  main.py             路由、鉴权、请求审计中间件、页面
  models.py           业务表：统一 id/org_id/site_id/created_at/created_by/updated_at/deleted_at
  settings.py         全部配置来自环境变量，redacted() 供日志脱敏
  security/           robots 解析、出站地址校验
  services/           抓取、管道、工作流、存储、桩客户端
  templates/          员工版与对外版简报模板（Markdown / HTML）
stubs/                虚构来源站点、模型网关、CRM、站内通知
  data/members.json   10 家虚构会员企业名册
alembic/              迁移脚本（初始 schema 与 ORM 元数据一致）
tests/                端到端与策略单元测试
  test_main_chain.py  主链路
  test_anomaly_chains.py  4 条异常链路
  test_expiry.py      过期下线与草稿剔除
  test_pages_e2e.py   3 个 Playwright 页面用例
  test_unit_policy.py robots 与 SSRF 策略
scripts/start_stubs.py  单进程起四个桩（无编排器时使用）
evidence/             运行报告、JUnit、页面截图
```

## 3. 环境准备

- Python 3.11 及以上
- 容器运行时：Docker 或 Podman，含 compose 子命令（下文命令以 docker 为例）
- 本机不需要另装 PostgreSQL / Redis / 对象存储，全部由编排提供

先把编排用的变量文件准备好，缺 `POSTGRES_PASSWORD` 时 compose 会直接报错而不是
用某个默认口令起库：

```bash
cp .env.example .env
```

依赖安装：

```bash
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
```

## 4. 起栈并跑测试

```bash
# 1) 构建被测应用与测试镜像
docker compose build

# 2) 起依赖（数据库、缓存、对象存储、四个桩、被测应用）
docker compose up -d db redis s3-store-stub site-stub model-gateway-stub crm-stub notifier-stub app

# 3) 建一个专用库交给迁移，库里已有的版本表不会互相干扰
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "drop database if exists $POSTGRES_STAGE_DB" \
  -c "create database $POSTGRES_STAGE_DB"

# 4) 建表并跑套件：迁移、套件、耗时卡口三步各自留档
docker compose run --rm e2e-tests python scripts/e2e_stages.py schema
docker compose run --rm e2e-tests python scripts/e2e_stages.py suite
docker compose run --rm e2e-tests python scripts/e2e_stages.py budget --limit 900

# 5) 收工
docker compose down -v
```

只跑单组用例：

```bash
docker compose run --rm e2e-tests python -m pytest tests/test_anomaly_chains.py -q
```

## 5. 无编排器时的本地跑法

没有容器运行时也可以在本机跑：套件会自己起四个桩（来源站点、模型网关、CRM、通知）
并映射到逻辑主机名，
只需给出一个可写的 PostgreSQL 16 连接串。桩的套接字改写由 `STUB_HOST_ALIASES`
完成，出站校验看到的仍是逻辑主机名，不因本地端口而放宽。

```bash
export E2E_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME"
python -m pytest tests -q --html=evidence/report.html --self-contained-html
```

未设置 `E2E_DATABASE_URL` 时，依赖数据库的用例会跳过而不是假装通过。

## 6. 桩服务说明

| 服务 | 逻辑端口 | 关键端点 | 作用 |
| --- | --- | --- | --- |
| 虚构来源站点 | 8081 | `/robots.txt`、`/news/*`、`/internal/*`、`/redirect-internal`、`/news/no-origin-page` | 提供合规页、被 robots 禁止的页、跳内网的 302、无原文链接的页 |
| 模型网关 | 8082 | `/v1/summarise` | 确定性摘要与标签，`/v1/calls` 可查调用记录 |
| CRM | 8083 | `/api/v1/members`、`/api/v1/account-managers` | 10 家虚构会员企业与两名会员经理 |
| 站内通知 | 8084 | `POST /api/v1/notifications` | 按 `idempotency_key` 去重，可回查投递结果 |
| S3 兼容对象存储 | 9000 | `PUT/HEAD/GET /{bucket}/{key}` | 导出文件真正落盘；应用侧走 boto3 路径式寻址，与生产同一段代码 |

对象存储是自实现的小服务，不做签名校验、只保留对象字节；它存在的理由是让导出链路
经过真实的网络客户端，而不是在进程内被替换成字典。生产里换成任意 S3 兼容服务即可，
应用只认 `STORAGE_BACKEND` 与 `S3_*`。

所有数据均为虚构，不含真实个人信息或企业信息。

## 7. 对接点

| 能力 | 本单实现 | 将来对接 |
| --- | --- | --- |
| 来源站点抓取 | 虚构站点桩 + 出站白名单 | 真实站点，白名单按域名维护 |
| 摘要与标签 | 模型网关桩，确定性输出 | 内部模型网关，仅换 `MODEL_GATEWAY_BASE_URL` |
| 会员企业与经理 | CRM 桩，10 家虚构企业 | 会员 CRM，仅换 `CRM_BASE_URL` |
| 站内通知 | 通知桩，幂等键去重 | 站内信 / 消息中心，仅换 `NOTIFIER_BASE_URL` |
| 文件导出 | 本地目录或栈内 S3 兼容服务 | 生产对象存储，换 `STORAGE_BACKEND` 与 `S3_*` |
| 定时调度 | 可注入时钟 + 作业端点 | 调度器，作业端点保持不变 |

## 8. 测试覆盖与实测

33 个用例。交付时在本机（Windows、Python 3.11.9、真实 PostgreSQL 16、对象存储桩以同
一份代码起在本地端口，其余四个桩以进程内方式起）实测三个阶段：

| 阶段 | 命令 | 实测 | 退出码 |
| --- | --- | --- | --- |
| 迁移建表 | `python scripts/e2e_stages.py schema` | 2.42 秒 | 0 |
| 整套测试 | `python scripts/e2e_stages.py suite` | 102.38 秒（`33 passed in 94.77s`） | 0 |
| 耗时卡口 | `python scripts/e2e_stages.py budget --limit 900` | 102.38 秒，未超 900 | 0 |

没有对象存储端点时，那两个用例按 `skipif` 跳过而不是假装通过。

一次运行产出 `evidence/report.html`、`evidence/junit.xml`、`evidence/stages.jsonl`
与六张页面截图，报告与截图的副本放在 `docs/checks/`，逐步记录见 `docs/CHECKS.md`。

整栈编排的真实执行在 CI（GitHub Actions，ubuntu 运行器）。第 6 次运行
（`47663412549`）结论成功，作业 155 秒、整次运行 159 秒，分步：镜像构建 116 秒、
起整栈 20 秒、迁移 2 秒、整套用例 10 秒（`33 passed in 5.81s`，阶段记录 7.61 秒）、
耗时卡口 2 秒、上传报告 1 秒、收栈 1 秒，堆栈总耗时 150 秒。

工作流把卡口放在整套测试本身（`budget --limit 900`），与上面第二行是同一个判据；
镜像构建时间不进门禁，因为它随运行器缓存波动，但整条链路的墙钟数字照上面一行如实给出。

## 9. 配置项

全部来自环境变量：`DATABASE_URL`、`REDIS_URL`、`STORAGE_BACKEND`、`STORAGE_DIR`、
`S3_ENDPOINT`、`S3_BUCKET`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、
`SOURCE_SITE_BASE_URL`、`MODEL_GATEWAY_BASE_URL`、`CRM_BASE_URL`、`NOTIFIER_BASE_URL`、
`SSRF_ALLOW_HOSTS`、`SSRF_DENY_HOSTS`、`LOG_DIR`、`UI_STAFF_ID`、`UI_SUPERVISOR_ID`。
仓库内不含任何密钥；部署时由运行环境注入。

## 10. 合规要点

- 业务表统一携带 `id`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`，删除走软删除
- 金额以分存整数（模型调用成本 `cost_cents`）
- robots 按 RFC 9309 选择代理分组，最长路径优先，同长度 Allow 胜出
- 出站请求逐跳校验：禁止回环、私网、链路本地与云元数据地址，只放行 80/443
- 每次拦截都写一条审计行与一条结构化日志，断言同时校验状态码、日志与条目状态
- 请求身份由 `X-Actor` 请求头注入，这是为了构造"主管审批自己核对的条目"这类越权
  断言而做的受控替身，不是生产鉴权设计；真实部署必须换成正式认证与权限模型
- 仓库里没有任何凭据：`.env` 被 `.gitignore` 忽略，`.env.example` 只有一次性测试栈
  的本地值，CI 的口令与对象存储密钥来自工作流环境变量
