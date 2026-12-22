# Plans against a mocked AWS: no account, no cost. It evaluates every expression, for_each and
# check the way a real plan does, so a wrong wiring shows here instead of halfway through an apply.
#   terraform init -backend=false && terraform test

mock_provider "aws" {
  source = "./tests/mocks/aws"
}

variables {
  image_tag = "50d64a7"
}

# Known at plan time, so the CSP and task role wiring can be checked.
override_resource {
  target          = aws_s3_bucket.uploads
  override_during = plan
  values          = { bucket_regional_domain_name = "up.s3.ap-southeast-1.amazonaws.com" }
}
override_resource {
  target          = aws_iam_role.task["worker"]
  override_during = plan
  values          = { arn = "arn:aws:iam::123456789012:role/worker" }
}
override_resource {
  target          = aws_iam_role.task["renderer"]
  override_during = plan
  values          = { arn = "arn:aws:iam::123456789012:role/renderer" }
}

run "demo" {
  command = plan

  assert {
    condition     = toset(keys(aws_ecs_service.service)) == toset(["api", "worker", "renderer", "gateway"])
    error_message = "Reranking and embeddings are provider APIs, so no service runs a model."
  }
  assert {
    condition     = output.image_tag == "50d64a7"
    error_message = "infra/scripts/tf.sh reads the deployed tag back from this output."
  }
  assert {
    condition     = length(aws_subnet.public) == 2 && length(aws_subnet.data) == 2
    error_message = "Two AZs, even where the region has three."
  }
  assert {
    condition     = contains(keys(aws_cloudwatch_metric_alarm.alarm), "jev-fallbacks") && contains(keys(aws_cloudwatch_metric_alarm.alarm), "jev-key-or-credit")
    error_message = "Jev falling back must raise an alarm."
  }
  assert {
    condition     = length(aws_cloudwatch_log_metric_filter.quality) == 2 * length(local.quality_metrics) && aws_cloudwatch_log_metric_filter.quality["ChatRefused-api"].metric_transformation[0].value == "$.refused"
    error_message = "Every quality field is counted from both the api and the worker logs."
  }
  assert {
    condition     = contains(keys(aws_cloudwatch_metric_alarm.alarm), "fact-check-failing")
    error_message = "A failing fact-check judge must raise an alarm: drafts would go out unchecked."
  }
  assert {
    condition = alltrue([for name in ["llm-key-or-credit", "chat-failing", "job-failed"] :
      contains(keys(aws_cloudwatch_metric_alarm.alarm), name) && contains(
        [for f in aws_cloudwatch_log_metric_filter.failure : f.metric_transformation[0].name],
      aws_cloudwatch_metric_alarm.alarm[name].metric_name)
    && aws_cloudwatch_metric_alarm.alarm[name].namespace == "Microlearning/demo/Failures"])
    error_message = "A refused key, a failed chat stream and a failed job must each raise an alarm fed by a log filter."
  }
  assert {
    condition = alltrue([for name in ["read-slow", "chat-slow"] :
      aws_cloudwatch_metric_alarm.alarm[name].extended_statistic == "p95" && aws_cloudwatch_metric_alarm.alarm[name].statistic == null
      && contains([for f in aws_cloudwatch_log_metric_filter.latency : f.metric_transformation[0].name], aws_cloudwatch_metric_alarm.alarm[name].metric_name)
    && aws_cloudwatch_metric_alarm.alarm[name].namespace == "Microlearning/demo/Latency"])
    error_message = "Slow reads and slow chat answers must each raise an alarm on their p95, fed by a log filter."
  }
  assert {
    condition     = length(jsondecode(aws_cloudwatch_dashboard.quality.dashboard_body).widgets) == 3
    error_message = "The AI quality dashboard has its three rates."
  }
  assert {
    # CloudWatch rejects the body unless every metric line is itself a list: ["namespace", "name", {...}].
    condition     = alltrue([for w in jsondecode(aws_cloudwatch_dashboard.quality.dashboard_body).widgets : alltrue([for m in w.properties.metrics : can(m[0])]) && length(w.properties.metrics) % 3 == 0])
    error_message = "A dashboard metric line is not a list."
  }
  assert {
    condition     = local.connections_peak == 4 * 22 + 8 * 32 + 4 * 11 + 5
    error_message = "Connection budget changed: ${local.connections_peak}."
  }
  assert {
    condition     = strcontains(local.tasks.api.environment.FORWARDED_ALLOW_IPS, "10.40.0.0/16") && strcontains(local.tasks.api.environment.FORWARDED_ALLOW_IPS, "13.32.0.0/15")
    error_message = "uvicorn must trust the load balancer and CloudFront, and nothing else."
  }
  assert {
    condition = (
      contains(keys(local.secrets_by_task.gateway), "OPENROUTER_API_KEY")
      && contains(keys(local.secrets_by_task.gateway), "GEMINI_API_KEY")
      && !contains(keys(local.secrets_by_task.api), "OPENROUTER_API_KEY")
      && !contains(keys(local.secrets_by_task.worker), "OPENROUTER_API_KEY")
      && !contains(keys(local.secrets_by_task.renderer), "OPENROUTER_API_KEY")
    )
    error_message = "Provider keys reach the gateway only, and the demo keeps its GEMINI_API_KEY fallback."
  }
  assert {
    condition = (
      !contains(keys(local.secrets_by_task.api), "APP_WORKER_DATABASE_URL")
      && !contains(keys(local.secrets_by_task.api), "MOODLE_TOKEN")
      && !contains(keys(local.secrets_by_task.worker), "SECRET_KEY")
      && !contains(keys(local.secrets_by_task.worker), "MOODLE_TOKEN")
      && !contains(keys(local.secrets_by_task.worker), "APP_RUNTIME_DATABASE_URL")
      && toset(keys(local.secrets_by_task.renderer)) == toset(["APP_WORKER_DATABASE_URL", "LLM_GATEWAY_KEY"])
    )
    error_message = "Each task receives only the secrets its process role needs."
  }
  assert {
    condition = (
      local.tasks.api.environment.PROCESS_ROLE == "api"
      && local.tasks.worker.environment.PROCESS_ROLE == "worker"
      && local.tasks.renderer.environment.PROCESS_ROLE == "renderer"
      && local.tasks.renderer.task_role == "arn:aws:iam::123456789012:role/renderer"
      && local.tasks.renderer.task_role != local.tasks.worker.task_role
      && toset([for s in data.aws_iam_policy_document.renderer_task.statement : s.sid]) == toset(["Media", "ScaleInProtection"])
      && toset(keys(aws_iam_role_policy.ecs_exec)) == toset(["api", "worker"])
    )
    error_message = "Renderer runs with its own media-only IAM task role and without ECS Exec."
  }
  assert {
    condition = (
      local.tasks.worker.environment.QUEUE_METRICS_NAMESPACE == "Microlearning/demo/Jobs"
      && aws_cloudwatch_metric_alarm.worker_backlog.namespace == "Microlearning/demo/Jobs"
      && aws_cloudwatch_metric_alarm.worker_idle.namespace == "Microlearning/demo/Jobs"
      && aws_cloudwatch_metric_alarm.renderer_backlog.namespace == "Microlearning/demo/Jobs"
      && aws_cloudwatch_metric_alarm.renderer_idle.namespace == "Microlearning/demo/Jobs"
      && aws_cloudwatch_log_metric_filter.jev_fallback["api"].metric_transformation[0].namespace == "Microlearning/demo/Retrieval"
      && aws_cloudwatch_log_metric_filter.quality["ChatRefused-api"].metric_transformation[0].namespace == "Microlearning/demo/Quality"
      && aws_cloudwatch_metric_alarm.alarm["jev-fallbacks"].namespace == "Microlearning/demo/Retrieval"
      && aws_cloudwatch_metric_alarm.alarm["fact-check-failing"].namespace == "Microlearning/demo/Quality"
      && aws_cloudwatch_metric_alarm.alarm["job-waiting"].namespace == "Microlearning/demo/Jobs"
      && jsondecode(aws_cloudwatch_dashboard.quality.dashboard_body).widgets[0].properties.metrics[0][0] == "Microlearning/demo/Quality"
    )
    error_message = "Every custom CloudWatch metric namespace must be scoped to var.environment."
  }
  assert {
    condition = (
      one(aws_budgets_budget.monthly.cost_filter).name == "TagKeyValue"
      && one(one(aws_budgets_budget.monthly.cost_filter).values) == "user:Environment$demo"
    )
    error_message = "Monthly budget must filter by this environment's Environment tag."
  }
  assert {
    condition = (
      aws_s3_bucket.uploads.force_destroy == true
      && length(aws_s3_bucket_versioning.uploads) == 0
      && aws_db_instance.main.apply_immediately == true
      && aws_elasticache_replication_group.main.apply_immediately == true
    )
    error_message = "Demo keeps fast destroy and immediate apply when db_deletion_protection is false."
  }
  assert {
    condition = (
      !contains(keys(aws_vpc_security_group_egress_rule.all), "alb")
      && aws_vpc_security_group_egress_rule.alb_to_api.ip_protocol == "tcp"
      && aws_vpc_security_group_egress_rule.alb_to_api.from_port == 8000
      && aws_vpc_security_group_egress_rule.alb_to_api.to_port == 8000
    )
    error_message = "ALB egress must be restricted to the api security group on port 8000."
  }
  assert {
    condition     = contains(keys(local.secrets_by_task.migrate), "DATABASE_URL") && !contains(keys(local.secrets_by_task.api), "DATABASE_URL")
    error_message = "Only the migration may hold the owner's URL."
  }
  assert {
    condition     = local.tasks.worker.environment.QUEUE_METRICS == "true" && !contains(keys(local.tasks.api.environment), "QUEUE_METRICS")
    error_message = "The workers report the queue depth."
  }
  assert {
    condition     = tonumber(local.tasks.worker.environment.WORKER_SHUTDOWN_GRACE_SECONDS) < local.tasks.worker.stop_timeout
    error_message = "The worker must release its jobs before ECS kills it."
  }
  assert {
    condition = (local.tasks.worker.environment.WORKER_QUEUE == "general" && local.tasks.renderer.environment.WORKER_QUEUE == "render"
    && local.tasks.renderer.environment.WORKER_POOL_SIZE == "1" && !contains(keys(local.tasks.renderer.environment), "QUEUE_METRICS"))
    error_message = "Renders run one per task on the renderer service, every other job on the workers, which report both queues."
  }
  assert {
    condition     = aws_ecs_service.service["renderer"].desired_count == 0 && aws_cloudwatch_metric_alarm.renderer_backlog.metric_name == "RenderJobsReady"
    error_message = "The renderer starts at zero and is started by the renders waiting."
  }
  assert {
    condition     = aws_lb_target_group.api.health_check[0].path == "/ready"
    error_message = "The load balancer checks /ready."
  }
  assert {
    condition     = local.tasks.api.environment.UPLOAD_S3_REGION == "ap-southeast-1"
    error_message = "A presigned POST must name the bucket's regional endpoint."
  }
  assert {
    condition     = local.tasks.api.environment.SELF_REGISTRATION == "false"
    error_message = "A public deployment must not let anyone register: the quota is per account."
  }
  assert {
    condition     = one(aws_s3_bucket_cors_configuration.uploads.cors_rule).allowed_methods == toset(["POST"])
    error_message = "The browser may only POST to the uploads bucket."
  }
}

run "a_scale_the_database_cannot_hold_is_reported" {
  command = plan

  variables {
    worker = { cpu = 1024, memory = 3072, min = 1, max = 16, pool_size = 4 }
  }

  expect_failures = [check.connection_budget]
}

run "worker_cannot_scale_to_zero" {
  command = plan

  variables {
    worker = { cpu = 1024, memory = 3072, min = 0, max = 8, pool_size = 4 }
  }

  expect_failures = [var.worker]
}

run "the_page_may_talk_only_to_itself_and_the_uploads_bucket" {
  command = plan

  # A local terraform.tfvars may name a Moodle; this run is about the page without one.
  variables {
    moodle_wwwroot = ""
  }

  override_resource {
    target          = aws_cloudfront_response_headers_policy.security
    override_during = plan
    values          = { id = "security-headers" }
  }

  assert {
    condition     = strcontains(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "connect-src 'self' https://up.s3.ap-southeast-1.amazonaws.com;")
    error_message = "The browser posts uploads to the bucket and talks to nothing else: ${aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy}"
  }
  assert {
    condition     = strcontains(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "img-src 'self' data: blob:;") && strcontains(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "font-src 'self' data:;") && endswith(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "frame-ancestors 'none'")
    error_message = "No outside images, and no framing without an LMS: ${aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy}"
  }
  assert {
    condition     = !strcontains(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "fonts.g")
    error_message = "Fonts are self-hosted, so the page sends nothing to Google"
  }
  assert {
    condition     = aws_cloudfront_response_headers_policy.security.security_headers_config[0].referrer_policy[0].referrer_policy == "strict-origin-when-cross-origin" && strcontains(one([for item in aws_cloudfront_response_headers_policy.security.custom_headers_config[0].items : item.value if item.header == "Permissions-Policy"]), "camera=()")
    error_message = "Links leak only the origin, and the page cannot ask for the camera"
  }
  assert {
    condition     = strcontains(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "media-src 'self' blob: data: https://up.s3.ap-southeast-1.amazonaws.com;")
    error_message = "Videos play from a presigned bucket link or a blob, with an inline WebVTT captions track: ${aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy}"
  }
  assert {
    condition = alltrue([
      aws_cloudfront_distribution.main.default_cache_behavior[0].response_headers_policy_id == "security-headers",
      aws_cloudfront_distribution.main.ordered_cache_behavior[0].response_headers_policy_id == "security-headers",
    ])
    error_message = "Both behaviours carry the security headers."
  }
}

run "an_lms_may_frame_the_page" {
  command = plan

  variables {
    moodle_wwwroot = "https://moodle.example.edu/lms"
  }

  assert {
    condition     = endswith(aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy, "frame-ancestors https://moodle.example.edu")
    error_message = "frame-ancestors is the LMS origin: ${aws_cloudfront_response_headers_policy.security.security_headers_config[0].content_security_policy[0].content_security_policy}"
  }
}

run "optional_secrets_only_injected_when_enabled" {
  command = plan

  variables {
    moodle_base_url = "https://moodle.example.edu"
  }

  assert {
    condition = (
      contains(keys(local.secrets_by_task.gateway), "GEMINI_API_KEY")
      && !contains(keys(local.secrets_by_task.api), "GEMINI_API_KEY")
      && !contains(keys(local.secrets_by_task.worker), "GEMINI_API_KEY")
      && contains(keys(local.secrets_by_task.api), "MOODLE_TOKEN")
      && !contains(keys(local.secrets_by_task.worker), "MOODLE_TOKEN")
      && !contains(keys(local.secrets_by_task.renderer), "MOODLE_TOKEN")
    )
    error_message = "Optional secrets must reach only the task that uses them when enabled."
  }
}

run "cloudfront_domain_requires_acm_certificate" {
  command = plan

  variables {
    domain_name = "lms.example.edu"
  }

  expect_failures = [var.cloudfront_acm_certificate_arn]
}

run "alb_tls_certificate_requires_alb_domain" {
  command = plan

  variables {
    alb_acm_certificate_arn = "arn:aws:acm:ap-southeast-1:123456789012:certificate/alb-1"
  }

  expect_failures = [var.alb_acm_certificate_arn]
}
