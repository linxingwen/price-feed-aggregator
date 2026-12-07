# 多平台商品 Feed 聚合与比价后端（Price Feed Aggregator）

一个面向跨境电商多源比价场景的 **Python + Django + ETL + SQL + 缓存** 后端服务。

## 架构概览

```text
data/feed_a.json  ─┐
data/feed_b.csv   ─┼─► etl/pipeline.py (清洗·去重·异常隔离) ─► db.sqlite3 (products / merchant_offers / etl_errors)
data/feed_c.xml   ─┘                                                 │
                                                                     ▼
                                             Django REST API (/api/products/ · /api/etl/errors/)
                                                                     ▲
                                                                     │
                                                        Cache (LocMem / Redis)
```

## 快速运行

```powershell
# 1. 激活虚拟环境并运行 ETL 管线
.\.venv\Scripts\python.exe etl\pipeline.py

# 2. 运行全部 pytest 自动化测试
.\.venv\Scripts\pytest.exe -v

# 3. 启动 Django 本地服务（可选：设置 $env:REDIS_URL="redis://127.0.0.1:6379/1" 切换 Redis）
.\.venv\Scripts\python.exe manage.py runserver 8000
```

### API 接口清单
- `GET /api/products/`：商品比价列表（支持 `?brand=Gucci`、`?q=Nike` 过滤，响应头含 `X-Cache: MISS/HIT`）
- `GET /api/products/<sku>/`：单个商品详情及按价格升序排列的各商家报价
- `GET /api/etl/errors/`：查看最近一次 ETL 拦截的脏数据明细
- `POST /api/etl/run/`：触发 ETL 重新同步并刷新缓存

---

## 3 分钟面试口述指南（对照理解）

1. **为什么拆成 `products` 和 `merchant_offers` 两张表？**
   同一个 SKU 会在不同商家卖不同价格。主表按 `sku` 去重存商品基础信息，报价表按 `(sku, merchant)` 联合唯一存各家价格和库存，通过 `LEFT JOIN + GROUP BY` 算出全网最低价和在售商家数。
2. **脏数据怎么处理？**
   多商家 Feed 常有缺 SKU、负价格、非法字符串等脏数据。`clean_record()` 校验不过时不会让整批脚本崩溃，而是拦截后记入 `etl_errors` 表方便排查。
3. **重复跑 ETL 会不会多出重复数据？**
   不会，入库使用 `ON CONFLICT ... DO UPDATE`（Upsert 幂等更新），跑十遍结果也完全一致。
4. **缓存怎么配合使用？**
   `GET /api/products/` 先查缓存（响应头返回 `X-Cache: HIT` 或 `MISS`），当 `POST /api/etl/run/` 重新同步商品数据时自动调用 `cache.clear()` 避免读到旧价格。
