-- ============================================================
-- DWD / ADS 层
--
-- DWD（明细层）：清洗后的业务明细，一行一个商品明细，已关联好维度。
--                 原则是"只放可信数据"，脏数据不进 DWD，而是进 dwd_bad_records。
-- ADS（应用层）：面向分析场景的指标表，一个业务问题一张表。
-- ============================================================

-- ---------- 日期维表 ----------
CREATE TABLE IF NOT EXISTS dim_date (
  date_key    INT      NOT NULL COMMENT 'yyyyMMdd',
  full_date   DATE     NOT NULL,
  year        SMALLINT NOT NULL,
  month       TINYINT  NOT NULL,
  day         TINYINT  NOT NULL,
  weekday     TINYINT  NOT NULL COMMENT '1=周一 … 7=周日',
  is_weekend  TINYINT  NOT NULL COMMENT '1周末 0工作日',
  week_of_year TINYINT NOT NULL,
  PRIMARY KEY (date_key),
  KEY idx_date (full_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='日期维度';

-- ---------- DWD：订单明细宽表 ----------
CREATE TABLE IF NOT EXISTS dwd_order_detail (
  item_id            BIGINT        NOT NULL,
  order_id           BIGINT        NOT NULL,
  product_id         BIGINT        NOT NULL,
  user_id            BIGINT        NOT NULL,
  channel_id         INT           NOT NULL,
  channel_name       VARCHAR(50)   NULL,
  channel_type       VARCHAR(20)   NULL,
  category_id        INT           NULL COMMENT '二级类目',
  category_name      VARCHAR(50)   NULL,
  parent_category_id INT           NULL COMMENT '一级类目',
  parent_category_name VARCHAR(50) NULL,
  brand              VARCHAR(50)   NULL,
  quantity           INT           NOT NULL,
  unit_price         DECIMAL(10,2) NOT NULL,
  item_amount        DECIMAL(12,2) NOT NULL COMMENT '明细金额 = 数量 × 单价',
  order_total_amount DECIMAL(12,2) NOT NULL COMMENT '订单商品总额',
  order_pay_amount   DECIMAL(12,2) NOT NULL COMMENT '订单实付金额（去重后才是 GMV）',
  order_status       TINYINT       NOT NULL,
  order_date         DATE          NOT NULL,
  created_at         DATETIME      NOT NULL,
  paid_at            DATETIME      NULL,
  city               VARCHAR(50)   NULL,
  member_level       TINYINT       NULL,
  etl_batch_id       VARCHAR(32)   NOT NULL,
  etl_load_time      DATETIME      NOT NULL,
  PRIMARY KEY (item_id),
  KEY idx_order_date (order_date),
  KEY idx_order (order_id),
  KEY idx_parent_cat (parent_category_id),
  KEY idx_channel (channel_id),
  KEY idx_city (city)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='DWD-订单明细宽表';

-- ---------- 脏数据隔离区 ----------
CREATE TABLE IF NOT EXISTS dwd_bad_records (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  source_table VARCHAR(64)  NOT NULL COMMENT '来源表',
  record_key   VARCHAR(64)  NOT NULL COMMENT '主键值，便于回查',
  rule_name    VARCHAR(64)  NOT NULL COMMENT '触发的规则名',
  detail       VARCHAR(300) NULL COMMENT '具体情况',
  batch_id     VARCHAR(32)  NOT NULL,
  created_at   DATETIME     NOT NULL,
  PRIMARY KEY (id),
  KEY idx_rule (rule_name),
  KEY idx_batch (batch_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='脏数据隔离区：被 DWD 剔除的记录明细';

-- ---------- ADS：每日经营看板 ----------
CREATE TABLE IF NOT EXISTS ads_daily_gmv (
  stat_date      DATE          NOT NULL,
  order_cnt      INT           NOT NULL COMMENT '有效订单数（已完成）',
  pay_user_cnt   INT           NOT NULL COMMENT '支付用户数',
  gmv            DECIMAL(14,2) NOT NULL COMMENT 'GMV = 已完成订单实付金额和',
  avg_order_amt  DECIMAL(10,2) NOT NULL COMMENT '客单价 = GMV / 订单数',
  refund_amt     DECIMAL(14,2) NOT NULL COMMENT '当日退款到账金额',
  refund_rate    DECIMAL(8,4)  NOT NULL COMMENT '退款率 = 退款额 / GMV',
  gmv_dod        DECIMAL(8,4)  NULL COMMENT 'GMV 日环比',
  gmv_wow        DECIMAL(8,4)  NULL COMMENT 'GMV 周同比（对上上周同一天）',
  PRIMARY KEY (stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ADS-每日 GMV';

-- ---------- ADS：渠道投放效果 ----------
CREATE TABLE IF NOT EXISTS ads_channel_daily (
  stat_date    DATE          NOT NULL,
  channel_id   INT           NOT NULL,
  channel_name VARCHAR(50)   NOT NULL,
  channel_type VARCHAR(20)   NOT NULL,
  order_cnt    INT           NOT NULL,
  gmv          DECIMAL(14,2) NOT NULL,
  ad_cost      DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '当日投放花费',
  roi          DECIMAL(10,4) NULL COMMENT 'ROI = GMV / 广告花费；无投放为 NULL',
  PRIMARY KEY (stat_date, channel_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ADS-渠道每日效果';

-- ---------- ADS：类目销售 ----------
CREATE TABLE IF NOT EXISTS ads_category_daily (
  stat_date          DATE          NOT NULL,
  parent_category_id INT           NOT NULL,
  parent_category_name VARCHAR(50) NOT NULL,
  order_cnt          INT           NOT NULL COMMENT '去重订单数',
  item_qty           INT           NOT NULL COMMENT '销售件数',
  gmv                DECIMAL(14,2) NOT NULL COMMENT '商品金额口径（不含优惠）',
  PRIMARY KEY (stat_date, parent_category_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ADS-类目每日销售';

-- ---------- ADS：天气与订单 ----------
CREATE TABLE IF NOT EXISTS ads_city_weather_daily (
  stat_date    DATE          NOT NULL,
  city         VARCHAR(50)   NOT NULL,
  weather_type VARCHAR(16)   NOT NULL COMMENT 'rainy_heavy / rainy / dry / unknown',
  precipitation DECIMAL(6,1) NULL,
  temp_max     DECIMAL(5,1)  NULL,
  order_cnt    INT           NOT NULL,
  gmv          DECIMAL(14,2) NOT NULL,
  PRIMARY KEY (stat_date, city)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ADS-城市维度天气与订单';
