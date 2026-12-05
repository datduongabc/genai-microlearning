# The production sizes of infra/environments/production.tfvars, planned against the mocked AWS. Run with
#   terraform test -filter=tests/production.tftest.hcl -var-file=../environments/production.tfvars

mock_provider "aws" {
  source = "./tests/mocks/aws"
}

variables {
  image_tag = "50d64a7"
}

run "production_survives_a_zone_and_keeps_its_data" {
  command = plan

  assert {
    condition     = var.environment == "production" && aws_ecs_cluster.main.name == "microlearning-production"
    error_message = "Run with -var-file=../environments/production.tfvars."
  }
  assert {
    condition     = aws_db_instance.main.multi_az && aws_db_instance.main.deletion_protection
    error_message = "Production data survives a zone failing and a stray destroy."
  }
  assert {
    condition     = aws_appautoscaling_target.service["gateway"].min_capacity >= 2
    error_message = "One gateway task would stop every model call when it fails."
  }
  assert {
    condition     = local.connections_peak <= var.db_max_connections - 3
    error_message = "Production at full scale opens more connections than its database accepts."
  }
  assert {
    condition     = !aws_s3_bucket.uploads.force_destroy && aws_s3_bucket_versioning.uploads[0].versioning_configuration[0].status == "Enabled"
    error_message = "Production uploads bucket must disable force_destroy and enable versioning."
  }
  assert {
    condition = anytrue([
      for r in aws_s3_bucket_lifecycle_configuration.uploads.rule :
      r.status == "Enabled" && try(r.noncurrent_version_expiration[0].noncurrent_days, 0) == 30
    ])
    error_message = "Deleted production files stay restorable for 30 days, then expire."
  }
  assert {
    condition     = !contains(keys(local.secrets_by_task.gateway), "GEMINI_API_KEY")
    error_message = "Production must not inject the gemini-api-key placeholder."
  }
  assert {
    condition = (
      !var.enable_ecs_exec
      && alltrue([for s in values(aws_ecs_service.service) : !s.enable_execute_command])
      && length(aws_iam_role_policy.ecs_exec) == 0
    )
    error_message = "Production must disable ECS Exec and its ssmmessages IAM policy."
  }
  assert {
    condition     = !aws_db_instance.main.apply_immediately && !aws_elasticache_replication_group.main.apply_immediately
    error_message = "Production RDS and Valkey must wait for the maintenance window instead of applying immediately."
  }
  assert {
    condition = (
      !contains(keys(aws_vpc_security_group_egress_rule.all), "alb")
      && aws_vpc_security_group_egress_rule.alb_to_api.from_port == 8000
      && aws_vpc_security_group_egress_rule.alb_to_api.to_port == 8000
    )
    error_message = "Production ALB egress must be limited to the api tasks on port 8000."
  }
  assert {
    condition = (
      one(aws_budgets_budget.monthly.cost_filter).name == "TagKeyValue"
      && one(one(aws_budgets_budget.monthly.cost_filter).values) == "user:Environment$production"
    )
    error_message = "Production budget must filter by Environment=production."
  }
  assert {
    condition = (
      local.tasks.worker.environment.QUEUE_METRICS_NAMESPACE == "Microlearning/production/Jobs"
      && aws_cloudwatch_metric_alarm.worker_backlog.namespace == "Microlearning/production/Jobs"
      && aws_cloudwatch_metric_alarm.alarm["jev-fallbacks"].namespace == "Microlearning/production/Retrieval"
      && aws_cloudwatch_metric_alarm.alarm["fact-check-failing"].namespace == "Microlearning/production/Quality"
    )
    error_message = "Production CloudWatch metrics must use production namespaces."
  }
  assert {
    condition     = var.moodle_base_url == "" && var.moodle_wwwroot == ""
    error_message = "Production must not inherit a local demo Moodle ngrok address."
  }
}

run "production_with_custom_domain_and_origin_tls" {
  command = plan

  variables {
    domain_name                    = "lms.example.edu"
    cloudfront_acm_certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/cf-1"
    alb_domain_name                = "origin.lms.example.edu"
    alb_acm_certificate_arn        = "arn:aws:acm:ap-southeast-1:123456789012:certificate/alb-1"
  }

  assert {
    condition = (
      length(aws_lb_listener.https) == 1
      && length(aws_lb_listener.http) == 0
      && aws_vpc_security_group_ingress_rule.alb_from_cloudfront.from_port == 443
      && aws_vpc_security_group_ingress_rule.alb_from_cloudfront.to_port == 443
    )
    error_message = "Origin TLS switches ALB and its CloudFront ingress rule to HTTPS port 443."
  }
  assert {
    condition = (
      one([for o in aws_cloudfront_distribution.main.origin : o if o.origin_id == "api"]).domain_name == "origin.lms.example.edu"
      && one([for o in aws_cloudfront_distribution.main.origin : o if o.origin_id == "api"]).custom_origin_config[0].origin_protocol_policy == "https-only"
      && aws_cloudfront_distribution.main.viewer_certificate[0].cloudfront_default_certificate == false
      && aws_cloudfront_distribution.main.viewer_certificate[0].minimum_protocol_version == "TLSv1.2_2021"
      && output.url == "https://lms.example.edu"
      && local.tasks.api.environment.PUBLIC_URL == "https://lms.example.edu"
      && one(aws_s3_bucket_cors_configuration.uploads.cors_rule).allowed_origins == toset(["https://lms.example.edu"])
    )
    error_message = "Custom domain and ACM certificates enable end-to-end HTTPS across CloudFront, ALB, CORS and PUBLIC_URL."
  }
}
