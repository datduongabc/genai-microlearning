resource "aws_sns_topic" "alarms" {
  name = "${local.name}-alarms"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# --- Jev falling back to the search order (app/retrieval/reranker.py). Retrieval quality drops
# with no error anywhere, so this is the only way anyone learns of it. Requests and jobs both
# rerank, so both log groups count.

locals {
  metric_namespaces = {
    jobs      = "Microlearning/${var.environment}/Jobs"
    retrieval = "Microlearning/${var.environment}/Retrieval"
    quality   = "Microlearning/${var.environment}/Quality"
    failures  = "Microlearning/${var.environment}/Failures"
    latency   = "Microlearning/${var.environment}/Latency"
  }
  rerank_log_groups = { for k in ["api", "worker"] : k => aws_cloudwatch_log_group.task[k].name }
}

resource "aws_cloudwatch_log_metric_filter" "jev_fallback" {
  for_each       = local.rerank_log_groups
  name           = "jev-fallback"
  log_group_name = each.value
  pattern        = "{ $.message = \"jev_fallback*\" }"
  metric_transformation {
    name          = "JevFallbacks"
    namespace     = local.metric_namespaces.retrieval
    value         = "1"
    default_value = "0"
  }
}

# 401, 402, 403: the key or the credit, which lasts until someone acts. Logged at ERROR.
resource "aws_cloudwatch_log_metric_filter" "jev_needs_attention" {
  for_each       = local.rerank_log_groups
  name           = "jev-needs-attention"
  log_group_name = each.value
  pattern        = "{ ($.message = \"jev_fallback*\") && ($.level = \"ERROR\") }"
  metric_transformation {
    name          = "JevNeedsAttention"
    namespace     = local.metric_namespaces.retrieval
    value         = "1"
    default_value = "0"
  }
}

# --- Failures the load balancer does not see. A chat stream has sent its 200 before the model is called,
# and a job runs behind no request, so neither reaches the 5xx alarm however broken the AI is.

locals {
  failure_filters = {
    # app/llm/catalog.py note_refusal: a wrong key or an empty account, from every process that calls a model.
    llm-needs-attention-api      = { metric = "LlmNeedsAttention", group = "api", pattern = "{ $.message = \"llm_needs_attention*\" }" }
    llm-needs-attention-worker   = { metric = "LlmNeedsAttention", group = "worker", pattern = "{ $.message = \"llm_needs_attention*\" }" }
    llm-needs-attention-renderer = { metric = "LlmNeedsAttention", group = "renderer", pattern = "{ $.message = \"llm_needs_attention*\" }" }
    # devops/gateway/alerts.py: the same, when a fallback route hides it from the backend. Not JSON, so a plain term.
    llm-needs-attention-gateway = { metric = "LlmNeedsAttention", group = "gateway", pattern = "llm_needs_attention" }
    # app/api/chat.py _answer_events
    chat-failed = { metric = "ChatFailed", group = "api", pattern = "{ $.message = \"chat stream failed*\" }" }
    # app/jobs/queue.py: out of attempts for a reason that is not the lecturer's file.
    job-failed-worker   = { metric = "JobFailed", group = "worker", pattern = "{ $.system_failure IS TRUE }" }
    job-failed-renderer = { metric = "JobFailed", group = "renderer", pattern = "{ $.system_failure IS TRUE }" }
  }
}

resource "aws_cloudwatch_log_metric_filter" "failure" {
  for_each       = local.failure_filters
  name           = each.key
  log_group_name = aws_cloudwatch_log_group.task[each.value.group].name
  pattern        = each.value.pattern
  metric_transformation {
    name          = each.value.metric
    namespace     = local.metric_namespaces.failures
    value         = "1"
    default_value = "0"
  }
}

# --- How long people wait. The load balancer's own response time mixes page reads with requests that wait for a
# model, and sees a chat answer as done when its stream opens, so both come from the api's log.

locals {
  latency_filters = {
    # app/middleware.py RequestLogMiddleware
    ReadSeconds = { pattern = "{ $.message = \"request\" && $.method = \"GET\" }", field = "seconds" }
    # app/api/chat.py _log_trace
    ChatFirstWordSeconds = { pattern = "{ $.message = \"chat_trace\" }", field = "ttft_seconds" }
  }
}

resource "aws_cloudwatch_log_metric_filter" "latency" {
  for_each       = local.latency_filters
  name           = "latency-${each.key}"
  log_group_name = aws_cloudwatch_log_group.task["api"].name
  pattern        = each.value.pattern
  metric_transformation {
    name      = each.key
    namespace = local.metric_namespaces.latency
    value     = "$.${each.value.field}"
    unit      = "Seconds"
  }
}

# --- AI quality (app/chat/service.py report_answer, app/generation/fact_check.py _report, and the
# question checks in app/generation/module_generation_pipeline.py). Each answer or check logs one
# "ai_quality ..." line; these turn its fields into sums, and the dashboard divides them. Chat runs
# in the api, generation in the worker, so both log groups count.

locals {
  quality_metrics = {
    ChatAnswers          = { message = "ai_quality chat", field = "answers" }
    ChatRefused          = { message = "ai_quality chat", field = "refused" }
    ChatUncited          = { message = "ai_quality chat", field = "uncited" }
    ChatInventedSources  = { message = "ai_quality chat", field = "invented_sources" }
    QuestionsChecked     = { message = "ai_quality module_questions", field = "questions" }
    QuestionsFailedCheck = { message = "ai_quality module_questions", field = "failed_check" }
    FactsChecked         = { message = "ai_quality fact_check", field = "checked" }
    FactsUnsupported     = { message = "ai_quality fact_check", field = "unsupported" }
    FactCheckFailed      = { message = "ai_quality fact_check", field = "judge_failed" }
  }
  quality_filters = {
    for pair in setproduct(keys(local.quality_metrics), keys(local.rerank_log_groups)) :
    "${pair[0]}-${pair[1]}" => { metric = pair[0], group = local.rerank_log_groups[pair[1]] }
  }
}

resource "aws_cloudwatch_log_metric_filter" "quality" {
  for_each       = local.quality_filters
  name           = "quality-${each.value.metric}"
  log_group_name = each.value.group
  pattern        = "{ $.message = \"${local.quality_metrics[each.value.metric].message}\" }"
  metric_transformation {
    name      = each.value.metric
    namespace = local.metric_namespaces.quality
    value     = "$.${local.quality_metrics[each.value.metric].field}"
  }
}

# Rates rather than counts: a busy hour has more refusals without anything being worse. No alarm on
# them, since there is no baseline yet to say what is worse; the judge failing is the one that is
# plainly wrong whenever it happens, and it is an alarm below.
resource "aws_cloudwatch_dashboard" "quality" {
  dashboard_name = "${local.name}-ai-quality"
  dashboard_body = jsonencode({
    widgets = [for i, w in [
      { title = "Chat answers that refuse, had a sentence without a source, or cite a made-up source (%)", parts = [
        ["refused", "ChatRefused", "ChatAnswers"], ["uncited", "ChatUncited", "ChatAnswers"],
      ["invented", "ChatInventedSources", "ChatAnswers"]] },
      { title = "Questions that failed their own check (%)", parts = [["failed", "QuestionsFailedCheck", "QuestionsChecked"]] },
      { title = "Flashcard and video statements the sources do not support (%)", parts = [["unsupported", "FactsUnsupported", "FactsChecked"]] },
      ] : {
      type   = "metric"
      x      = (i % 2) * 12
      y      = floor(i / 2) * 6
      width  = 12
      height = 6
      properties = {
        title  = w.title
        region = var.region
        view   = "timeSeries"
        period = 3600
        stat   = "Sum"
        # Each entry must stay a list of its own; flatten() would melt them into one list of strings.
        metrics = concat(
          [for p in w.parts : [local.metric_namespaces.quality, p[1], { id = "${p[0]}_n", visible = false }]],
          [for p in w.parts : [local.metric_namespaces.quality, p[2], { id = "${p[0]}_d", visible = false }]],
          [for p in w.parts : [{ expression = "100 * ${p[0]}_n / ${p[0]}_d", label = p[0], id = p[0] }]],
        )
      }
    }]
  })
}

locals {
  alarms = merge(
    {
      jev-fallbacks = {
        description = "Jev failed and retrieval fell back to the search order more than 10 times in 5 minutes."
        namespace   = local.metric_namespaces.retrieval, metric = "JevFallbacks", statistic = "Sum"
        period      = 300, periods = 1, threshold = 10, operator = "GreaterThanThreshold", dimensions = {}
      }
      jev-key-or-credit = {
        description = "Jev refused the key or has no credit (401/402/403): every rerank falls back until someone acts."
        namespace   = local.metric_namespaces.retrieval, metric = "JevNeedsAttention", statistic = "Sum"
        period      = 60, periods = 1, threshold = 0, operator = "GreaterThanThreshold", dimensions = {}
      }
    },
    {
      fact-check-failing = {
        description = "The fact-check judge failed more than 5 times in 15 minutes: flashcards and videos reach lecturers unchecked."
        namespace   = local.metric_namespaces.quality, metric = "FactCheckFailed", statistic = "Sum"
        period      = 900, periods = 1, threshold = 5, operator = "GreaterThanThreshold", dimensions = {}
      }
      llm-key-or-credit = {
        description = "The AI gateway or provider refused the key or has no credit (401/402): AI features fail until someone acts."
        namespace   = local.metric_namespaces.failures, metric = "LlmNeedsAttention", statistic = "Sum"
        period      = 60, periods = 1, threshold = 0, operator = "GreaterThanThreshold", dimensions = {}
      }
      chat-failing = {
        description = "More than 3 chat answers failed in 5 minutes. They are not in api-5xx: the stream had already answered 200."
        namespace   = local.metric_namespaces.failures, metric = "ChatFailed", statistic = "Sum"
        period      = 300, periods = 1, threshold = 3, operator = "GreaterThanThreshold", dimensions = {}
      }
      job-failed = {
        description = "A background job ran out of attempts for a reason that is not the lecturer's file. The admin page can retry it."
        namespace   = local.metric_namespaces.failures, metric = "JobFailed", statistic = "Sum"
        period      = 300, periods = 1, threshold = 0, operator = "GreaterThanThreshold", dimensions = {}
      }
      read-slow = {
        description = "The slowest 5% of page reads have waited over 0.5 seconds for 15 minutes (scalable-design.md, section 3)."
        namespace   = local.metric_namespaces.latency, metric = "ReadSeconds", statistic = "p95"
        period      = 300, periods = 3, threshold = 0.5, operator = "GreaterThanThreshold", dimensions = {}
      }
      # The design aims at 3 seconds and the measured p95 is 4.82, so an alarm at 3 would never be quiet.
      chat-slow = {
        description = "The slowest 5% of chat answers have taken over 7 seconds to begin, for 15 minutes."
        namespace   = local.metric_namespaces.latency, metric = "ChatFirstWordSeconds", statistic = "p95"
        period      = 300, periods = 3, threshold = 7, operator = "GreaterThanThreshold", dimensions = {}
      }
      job-waiting = {
        description = "A due job has waited over 15 minutes for a worker (scalable-design.md, section 10)."
        namespace   = local.metric_namespaces.jobs, metric = "OldestReadyJobAgeSeconds", statistic = "Maximum"
        period      = 60, periods = 3, threshold = 900, operator = "GreaterThanThreshold", dimensions = {}
      }
      api-5xx = {
        description = "The api answered 5xx more than 20 times in 5 minutes."
        namespace   = "AWS/ApplicationELB", metric = "HTTPCode_Target_5XX_Count", statistic = "Sum"
        period      = 300, periods = 1, threshold = 20, operator = "GreaterThanThreshold"
        dimensions  = { LoadBalancer = aws_lb.main.arn_suffix, TargetGroup = aws_lb_target_group.api.arn_suffix }
      }
      api-unhealthy = {
        description = "An api task fails /ready."
        namespace   = "AWS/ApplicationELB", metric = "UnHealthyHostCount", statistic = "Maximum"
        period      = 60, periods = 3, threshold = 0, operator = "GreaterThanThreshold"
        dimensions  = { LoadBalancer = aws_lb.main.arn_suffix, TargetGroup = aws_lb_target_group.api.arn_suffix }
      }
      db-cpu = {
        description = "RDS CPU above 80% for 10 minutes."
        namespace   = "AWS/RDS", metric = "CPUUtilization", statistic = "Average"
        period      = 300, periods = 2, threshold = 80, operator = "GreaterThanThreshold"
        dimensions  = { DBInstanceIdentifier = aws_db_instance.main.identifier }
      }
      db-storage = {
        description = "RDS has under 2 GB free; storage autoscaling may have hit its maximum."
        namespace   = "AWS/RDS", metric = "FreeStorageSpace", statistic = "Minimum"
        period      = 300, periods = 1, threshold = 2 * 1024 * 1024 * 1024, operator = "LessThanThreshold"
        dimensions  = { DBInstanceIdentifier = aws_db_instance.main.identifier }
      }
      db-connections = {
        description = "Database connections above 80% of max_connections."
        namespace   = "AWS/RDS", metric = "DatabaseConnections", statistic = "Maximum"
        period      = 60, periods = 3, threshold = floor(var.db_max_connections * 0.8), operator = "GreaterThanThreshold"
        dimensions  = { DBInstanceIdentifier = aws_db_instance.main.identifier }
      }
    },
  )
}

resource "aws_cloudwatch_metric_alarm" "alarm" {
  for_each            = local.alarms
  alarm_name          = "${local.name}-${each.key}"
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  statistic           = startswith(each.value.statistic, "p") ? null : each.value.statistic
  extended_statistic  = startswith(each.value.statistic, "p") ? each.value.statistic : null
  period              = each.value.period
  evaluation_periods  = each.value.periods
  threshold           = each.value.threshold
  comparison_operator = each.value.operator
  dimensions          = each.value.dimensions
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# --- Budget: the $200 credit, warned at $50, $100 and $150 as scalable-design.md section 11 plans.

resource "aws_budgets_budget" "monthly" {
  name         = local.name
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  # Scope to this environment's Environment tag (versions.tf default_tags; activate Environment as
  # a Cost Allocation Tag in AWS Billing so demo spend does not trigger staging's budget).
  cost_filter {
    name   = "TagKeyValue"
    values = [format("user:Environment$%s", var.environment)]
  }

  # Spend before credits: by default a budget counts what is left after them, which is $0 for as
  # long as the credit lasts, so none of the warnings below would be sent until it had run out.
  cost_types {
    include_credit = false
    include_refund = false
  }

  dynamic "notification" {
    for_each = var.alarm_email == "" ? [] : [25, 50, 75]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alarm_email]
    }
  }

  dynamic "notification" {
    for_each = var.alarm_email == "" ? [] : [100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "FORECASTED"
      subscriber_email_addresses = [var.alarm_email]
    }
  }
}
