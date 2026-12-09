-- ============================================================
-- 数据质量与调度
--   dq_result        每条规则的执行结果
--   etl_pipeline_log 流水线每一步的耗时与状态
-- ============================================================

CREATE TABLE IF NOT EXISTS dq_result (
  result_id    BIGINT        NOT NULL AUTO_INCREMENT,
  batch_id     VARCHAR(32)   NOT NULL COMMENT '质量检查批次',
  rule_id      VARCHAR(32)   NOT NULL COMMENT '规则编号',
  rule_name    VARCHAR(80)   NOT NULL,
  category     VARCHAR(20)   NOT NULL COMMENT '唯一性/非空/一致性/业务规则/时效',
  severity     VARCHAR(8)    NOT NULL COMMENT 'ERROR 阻断 / WARN 告警',
  target_table VARCHAR(64)   NOT NULL,
  total_rows   INT           NOT NULL DEFAULT 0,
  failed_rows  INT           NOT NULL DEFAULT 0,
  metric_value DECIMAL(18,4) NULL COMMENT '规则关心的度量值，如最小值、波动率',
  threshold    DECIMAL(18,4) NULL,
  passed       TINYINT       NOT NULL COMMENT '1通过 0不通过',
  detail       VARCHAR(300)  NULL,
  exec_ms      INT           NULL,
  created_at   DATETIME      NOT NULL,
  PRIMARY KEY (result_id),
  KEY idx_batch (batch_id),
  KEY idx_rule (rule_id),
  KEY idx_passed (passed)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据质量检查结果';

CREATE TABLE IF NOT EXISTS etl_pipeline_log (
  run_id       VARCHAR(32)  NOT NULL COMMENT '流水线运行批次',
  step_no      TINYINT      NOT NULL,
  step_name    VARCHAR(64)  NOT NULL,
  status       VARCHAR(10)  NOT NULL COMMENT 'SUCCESS / FAILED / SKIPPED',
  start_time   DATETIME     NOT NULL,
  end_time     DATETIME     NULL,
  duration_sec DECIMAL(8,2) NULL,
  message      VARCHAR(500) NULL,
  PRIMARY KEY (run_id, step_no),
  KEY idx_start (start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='流水线步骤日志';
