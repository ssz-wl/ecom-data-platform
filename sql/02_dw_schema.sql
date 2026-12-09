-- ============================================================
-- ecom_dw：数仓库
-- 第 2 周只建 ODS 层（贴源层）+ ETL 元数据表
--
-- 设计原则：
--   1) ODS 表结构与源表保持一致，只追加 3 个 ETL 审计列，
--      目的是"任何一行都能回答它是哪一批、什么时候、从哪个系统来的"。
--   2) 主键与源表一致，这样可以用 INSERT ... ON DUPLICATE KEY UPDATE
--      做幂等写入，同一批数据重跑多少次结果都一样。
--   3) 增量游标列建索引，否则每次增量都会全表扫描。
-- ============================================================

-- ---------- ODS：维度表 ----------
CREATE TABLE IF NOT EXISTS ods_categories (
  category_id    INT          NOT NULL,
  category_name  VARCHAR(50)  NOT NULL,
  parent_id      INT          NOT NULL,
  level          TINYINT      NOT NULL,
  etl_batch_id   VARCHAR(32)  NOT NULL COMMENT '装载批次号',
  etl_load_time  DATETIME     NOT NULL COMMENT '装载时间',
  etl_src        VARCHAR(30)  NOT NULL COMMENT '来源系统',
  PRIMARY KEY (category_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-商品类目';

CREATE TABLE IF NOT EXISTS ods_channels (
  channel_id     INT          NOT NULL,
  channel_name   VARCHAR(50)  NOT NULL,
  channel_type   VARCHAR(20)  NOT NULL,
  etl_batch_id   VARCHAR(32)  NOT NULL,
  etl_load_time  DATETIME     NOT NULL,
  etl_src        VARCHAR(30)  NOT NULL,
  PRIMARY KEY (channel_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-渠道';

CREATE TABLE IF NOT EXISTS ods_products (
  product_id     BIGINT        NOT NULL,
  product_name   VARCHAR(120)  NOT NULL,
  category_id    INT           NOT NULL,
  brand          VARCHAR(50)   NOT NULL,
  cost_price     DECIMAL(10,2) NOT NULL,
  sale_price     DECIMAL(10,2) NOT NULL,
  status         TINYINT       NOT NULL,
  created_at     DATETIME      NOT NULL,
  etl_batch_id   VARCHAR(32)   NOT NULL,
  etl_load_time  DATETIME      NOT NULL,
  etl_src        VARCHAR(30)   NOT NULL,
  PRIMARY KEY (product_id),
  KEY idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-商品';

CREATE TABLE IF NOT EXISTS ods_users (
  user_id        BIGINT       NOT NULL,
  user_name      VARCHAR(50)  NOT NULL,
  gender         TINYINT      NOT NULL,
  city           VARCHAR(50)  NULL,
  register_time  DATETIME     NOT NULL,
  member_level   TINYINT      NOT NULL,
  etl_batch_id   VARCHAR(32)  NOT NULL,
  etl_load_time  DATETIME     NOT NULL,
  etl_src        VARCHAR(30)  NOT NULL,
  PRIMARY KEY (user_id),
  KEY idx_register (register_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-用户';

-- ---------- ODS：事实表 ----------
CREATE TABLE IF NOT EXISTS ods_orders (
  order_id         BIGINT        NOT NULL,
  user_id          BIGINT        NOT NULL,
  channel_id       INT           NOT NULL,
  order_status     TINYINT       NOT NULL,
  total_amount     DECIMAL(12,2) NOT NULL,
  discount_amount  DECIMAL(12,2) NOT NULL,
  pay_amount       DECIMAL(12,2) NOT NULL,
  created_at       DATETIME      NOT NULL,
  paid_at          DATETIME      NULL,
  updated_at       DATETIME      NOT NULL,
  etl_batch_id     VARCHAR(32)   NOT NULL,
  etl_load_time    DATETIME      NOT NULL,
  etl_src          VARCHAR(30)   NOT NULL,
  PRIMARY KEY (order_id),
  KEY idx_created (created_at),
  KEY idx_updated (updated_at),
  KEY idx_channel (channel_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-订单';

CREATE TABLE IF NOT EXISTS ods_order_items (
  item_id        BIGINT        NOT NULL,
  order_id       BIGINT        NOT NULL,
  product_id     BIGINT        NOT NULL,
  quantity       INT           NOT NULL,
  unit_price     DECIMAL(10,2) NOT NULL,
  amount         DECIMAL(12,2) NOT NULL,
  etl_batch_id   VARCHAR(32)   NOT NULL,
  etl_load_time  DATETIME      NOT NULL,
  etl_src        VARCHAR(30)   NOT NULL,
  PRIMARY KEY (item_id),
  KEY idx_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-订单明细';

CREATE TABLE IF NOT EXISTS ods_refunds (
  refund_id      BIGINT        NOT NULL,
  order_id       BIGINT        NOT NULL,
  refund_amount  DECIMAL(12,2) NOT NULL,
  refund_reason  VARCHAR(50)   NOT NULL,
  refund_status  TINYINT       NOT NULL,
  created_at     DATETIME      NOT NULL,
  updated_at     DATETIME      NOT NULL,
  etl_batch_id   VARCHAR(32)   NOT NULL,
  etl_load_time  DATETIME      NOT NULL,
  etl_src        VARCHAR(30)   NOT NULL,
  PRIMARY KEY (refund_id),
  KEY idx_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-退款';

CREATE TABLE IF NOT EXISTS ods_ad_spend (
  spend_id       BIGINT        NOT NULL,
  channel_id     INT           NOT NULL,
  stat_date      DATE          NOT NULL,
  campaign_name  VARCHAR(80)   NOT NULL,
  cost           DECIMAL(12,2) NOT NULL,
  impressions    INT           NOT NULL,
  clicks         INT           NOT NULL,
  etl_batch_id   VARCHAR(32)   NOT NULL,
  etl_load_time  DATETIME      NOT NULL,
  etl_src        VARCHAR(30)   NOT NULL,
  PRIMARY KEY (spend_id),
  KEY idx_date (stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-广告投放';

-- ---------- ETL 元数据 ----------
CREATE TABLE IF NOT EXISTS etl_watermark (
  table_name   VARCHAR(64)  NOT NULL COMMENT '源表名',
  cursor_col   VARCHAR(64)  NOT NULL COMMENT '游标列（自增ID 或 更新时间）',
  cursor_value VARCHAR(64)  NOT NULL COMMENT '上次抽取到的游标值（注意：不能叫 last_value，是 MySQL 保留字）',
  last_run_at  DATETIME     NOT NULL COMMENT '上次运行时间',
  updated_at   DATETIME     NOT NULL COMMENT '记录更新时间',
  PRIMARY KEY (table_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ETL 水位表：记录每张表抽到哪儿了';

CREATE TABLE IF NOT EXISTS etl_job_log (
  job_id         BIGINT       NOT NULL AUTO_INCREMENT,
  batch_id       VARCHAR(32)  NOT NULL COMMENT '批次号，同一批次内所有任务共享',
  job_name       VARCHAR(64)  NOT NULL COMMENT '任务名，一般为源表名',
  mode           VARCHAR(16)  NOT NULL COMMENT '抽取模式',
  start_time     DATETIME     NOT NULL,
  end_time       DATETIME     NULL,
  status         VARCHAR(10)  NOT NULL COMMENT 'RUNNING / SUCCESS / FAILED',
  rows_read      INT          NOT NULL DEFAULT 0,
  rows_written   INT          NOT NULL DEFAULT 0,
  message        VARCHAR(500) NULL,
  PRIMARY KEY (job_id),
  KEY idx_batch (batch_id),
  KEY idx_start (start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ETL 任务运行日志';

-- ============================================================
-- 外部数据源（第 2 周：API 采集 + 网页解析）
-- ============================================================
CREATE TABLE IF NOT EXISTS ods_weather (
  city_code      VARCHAR(20)   NOT NULL COMMENT '城市拼音码',
  city_name      VARCHAR(50)   NOT NULL COMMENT '城市中文名',
  stat_date      DATE          NOT NULL COMMENT '日期',
  temp_max       DECIMAL(5,1)  NULL COMMENT '最高温 ℃',
  temp_min       DECIMAL(5,1)  NULL COMMENT '最低温 ℃',
  precipitation  DECIMAL(6,1)  NULL COMMENT '降水量 mm',
  weather_code   INT           NULL COMMENT 'WMO 天气码',
  etl_batch_id   VARCHAR(32)   NOT NULL,
  etl_load_time  DATETIME      NOT NULL,
  etl_src        VARCHAR(30)   NOT NULL,
  PRIMARY KEY (city_code, stat_date),
  KEY idx_date (stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-天气（外部因素，用于分析对销量的影响）';

CREATE TABLE IF NOT EXISTS ods_book_price (
  book_id        VARCHAR(40)   NOT NULL COMMENT '由标题哈希得到的稳定主键',
  title          VARCHAR(300)  NOT NULL COMMENT '书名',
  price_gbp      DECIMAL(8,2)  NULL COMMENT '价格（英镑）',
  rating         TINYINT       NULL COMMENT '评分 1-5',
  in_stock       TINYINT       NOT NULL DEFAULT 0 COMMENT '是否有货',
  stock_qty      INT           NULL COMMENT '库存数量',
  product_url    VARCHAR(300)  NULL COMMENT '商品详情页',
  source_page    INT           NULL COMMENT '来源列表页页码',
  etl_batch_id   VARCHAR(32)   NOT NULL,
  etl_load_time  DATETIME      NOT NULL,
  etl_src        VARCHAR(30)   NOT NULL,
  PRIMARY KEY (book_id),
  KEY idx_rating (rating)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS-竞品价格（网页采集）';

CREATE TABLE IF NOT EXISTS etl_fetch_log (
  log_id         BIGINT       NOT NULL AUTO_INCREMENT,
  batch_id       VARCHAR(32)  NOT NULL COMMENT '批次号',
  source         VARCHAR(50)  NOT NULL COMMENT '数据源标识',
  endpoint       VARCHAR(300) NOT NULL COMMENT '请求地址',
  http_status    INT          NULL COMMENT 'HTTP 状态码',
  attempt        INT          NOT NULL DEFAULT 1 COMMENT '第几次尝试',
  success        TINYINT      NOT NULL DEFAULT 0 COMMENT '1成功 0失败',
  elapsed_ms     INT          NULL COMMENT '耗时毫秒',
  message        VARCHAR(500) NULL COMMENT '错误信息',
  created_at     DATETIME     NOT NULL,
  PRIMARY KEY (log_id),
  KEY idx_batch (batch_id),
  KEY idx_source (source)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='外部请求日志：每次请求（含失败重试）都记一条';
