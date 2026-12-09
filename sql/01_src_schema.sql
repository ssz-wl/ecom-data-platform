-- ============================================================
-- ecom_src：模拟业务库（上游数据源）
-- 8 张核心表，覆盖电商业务：用户、商品、类目、渠道、订单、订单明细、退款、广告投放
-- 说明：本库只负责"产生数据"，数仓的 ODS/DWD/ADS 在 ecom_dw 中另行建设
-- 所有表统一 InnoDB + utf8mb4
-- ============================================================

CREATE TABLE IF NOT EXISTS categories (
  category_id    INT          NOT NULL COMMENT '类目ID',
  category_name  VARCHAR(50)  NOT NULL COMMENT '类目名称',
  parent_id      INT          NOT NULL DEFAULT 0 COMMENT '父类目ID，0 表示一级类目',
  level          TINYINT      NOT NULL DEFAULT 1 COMMENT '层级：1一级 2二级',
  PRIMARY KEY (category_id),
  KEY idx_parent (parent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='商品类目表';

CREATE TABLE IF NOT EXISTS products (
  product_id     BIGINT        NOT NULL COMMENT '商品ID',
  product_name   VARCHAR(120)  NOT NULL COMMENT '商品名称',
  category_id    INT           NOT NULL COMMENT '所属二级类目ID',
  brand          VARCHAR(50)   NOT NULL COMMENT '品牌',
  cost_price     DECIMAL(10,2) NOT NULL COMMENT '成本价',
  sale_price     DECIMAL(10,2) NOT NULL COMMENT '销售价',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1上架 0下架',
  created_at     DATETIME      NOT NULL COMMENT '创建时间',
  PRIMARY KEY (product_id),
  KEY idx_category (category_id),
  KEY idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='商品表';

CREATE TABLE IF NOT EXISTS users (
  user_id        BIGINT       NOT NULL COMMENT '用户ID',
  user_name      VARCHAR(50)  NOT NULL COMMENT '用户名',
  gender         TINYINT      NOT NULL DEFAULT 0 COMMENT '0未知 1男 2女',
  city           VARCHAR(50)  NULL COMMENT '城市',
  register_time  DATETIME     NOT NULL COMMENT '注册时间',
  member_level   TINYINT      NOT NULL DEFAULT 1 COMMENT '会员等级 1-5',
  PRIMARY KEY (user_id),
  KEY idx_register (register_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

CREATE TABLE IF NOT EXISTS channels (
  channel_id     INT          NOT NULL COMMENT '渠道ID',
  channel_name   VARCHAR(50)  NOT NULL COMMENT '渠道名称',
  channel_type   VARCHAR(20)  NOT NULL COMMENT '渠道类型：search/social/ads/direct',
  PRIMARY KEY (channel_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='渠道表';

CREATE TABLE IF NOT EXISTS orders (
  order_id        BIGINT        NOT NULL COMMENT '订单ID',
  user_id         BIGINT        NOT NULL COMMENT '用户ID',
  channel_id      INT           NOT NULL COMMENT '来源渠道ID',
  order_status    TINYINT       NOT NULL COMMENT '1待付款 2待发货 3已发货 4已完成 5已取消 6退款中',
  total_amount    DECIMAL(12,2) NOT NULL COMMENT '商品总额',
  discount_amount DECIMAL(12,2) NOT NULL DEFAULT 0.00 COMMENT '优惠金额',
  pay_amount      DECIMAL(12,2) NOT NULL COMMENT '实付金额',
  created_at      DATETIME      NOT NULL COMMENT '下单时间',
  paid_at         DATETIME      NULL COMMENT '支付时间，未支付为 NULL',
  updated_at      DATETIME      NOT NULL COMMENT '更新时间',
  PRIMARY KEY (order_id),
  KEY idx_created (created_at),
  KEY idx_user (user_id),
  KEY idx_channel (channel_id),
  KEY idx_status (order_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='订单表';

CREATE TABLE IF NOT EXISTS order_items (
  item_id      BIGINT        NOT NULL COMMENT '明细ID',
  order_id     BIGINT        NOT NULL COMMENT '订单ID',
  product_id   BIGINT        NOT NULL COMMENT '商品ID',
  quantity     INT           NOT NULL COMMENT '购买数量',
  unit_price   DECIMAL(10,2) NOT NULL COMMENT '成交单价',
  amount       DECIMAL(12,2) NOT NULL COMMENT '明细金额 = 数量 * 单价',
  PRIMARY KEY (item_id),
  KEY idx_order (order_id),
  KEY idx_product (product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='订单明细表';

CREATE TABLE IF NOT EXISTS refunds (
  refund_id      BIGINT        NOT NULL COMMENT '退款ID',
  order_id       BIGINT        NOT NULL COMMENT '订单ID',
  refund_amount  DECIMAL(12,2) NOT NULL COMMENT '退款金额',
  refund_reason  VARCHAR(50)   NOT NULL COMMENT '退款原因',
  refund_status  TINYINT       NOT NULL COMMENT '1申请中 2已同意 3已拒绝 4已到账',
  created_at     DATETIME      NOT NULL COMMENT '申请时间',
  updated_at     DATETIME      NOT NULL COMMENT '更新时间',
  PRIMARY KEY (refund_id),
  KEY idx_order (order_id),
  KEY idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='退款表';

CREATE TABLE IF NOT EXISTS ad_spend (
  spend_id     BIGINT        NOT NULL COMMENT '投放记录ID',
  channel_id   INT           NOT NULL COMMENT '渠道ID',
  stat_date    DATE          NOT NULL COMMENT '投放日期',
  campaign_name VARCHAR(80)  NOT NULL COMMENT '投放计划名称',
  cost         DECIMAL(12,2) NOT NULL COMMENT '当日花费',
  impressions  INT           NOT NULL DEFAULT 0 COMMENT '曝光量',
  clicks       INT           NOT NULL DEFAULT 0 COMMENT '点击量',
  PRIMARY KEY (spend_id),
  KEY idx_date_channel (stat_date, channel_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='广告投放表';
