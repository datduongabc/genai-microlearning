# The staging sizes of infra/environments/staging.tfvars, planned against the mocked AWS. Run with
# that file, which the other test file must not get (it pins the demo sizes):
#   terraform test -filter=tests/staging.tftest.hcl -var-file=../environments/staging.tfvars

mock_provider "aws" {
  source = "./tests/mocks/aws"
}

variables {
  image_tag = "50d64a7"
}

run "staging_is_its_own_environment" {
  command = plan

  assert {
    condition     = var.environment == "staging" && aws_ecs_cluster.main.name == "microlearning-staging"
    error_message = "Run with -var-file=../environments/staging.tfvars: every name must carry staging, or it collides with demo."
  }
  assert {
    condition     = toset(keys(aws_ecs_service.service)) == toset(["api", "worker", "renderer", "gateway"])
    error_message = "Staging runs every service demo runs with Jev."
  }
  assert {
    condition     = local.connections_peak <= var.db_max_connections - 3
    error_message = "Staging at full scale opens more connections than its database accepts."
  }
  assert {
    condition     = aws_budgets_budget.monthly.limit_amount == "30"
    error_message = "Staging has its own small budget."
  }
  assert {
    condition = (
      one(aws_budgets_budget.monthly.cost_filter).name == "TagKeyValue"
      && one(one(aws_budgets_budget.monthly.cost_filter).values) == "user:Environment$staging"
    )
    error_message = "Staging budget must count only staging-tagged spend."
  }
  assert {
    condition = (
      local.tasks.worker.environment.QUEUE_METRICS_NAMESPACE == "Microlearning/staging/Jobs"
      && aws_cloudwatch_metric_alarm.worker_backlog.namespace == "Microlearning/staging/Jobs"
      && aws_cloudwatch_metric_alarm.renderer_backlog.namespace == "Microlearning/staging/Jobs"
      && aws_cloudwatch_metric_alarm.alarm["jev-fallbacks"].namespace == "Microlearning/staging/Retrieval"
      && aws_cloudwatch_metric_alarm.alarm["fact-check-failing"].namespace == "Microlearning/staging/Quality"
      && aws_cloudwatch_metric_alarm.alarm["job-waiting"].namespace == "Microlearning/staging/Jobs"
    )
    error_message = "Staging CloudWatch metrics must not share namespaces with demo or production."
  }
  assert {
    condition     = !contains(keys(local.secrets_by_task.gateway), "GEMINI_API_KEY")
    error_message = "Staging must not inject the gemini-api-key placeholder."
  }
  assert {
    condition     = var.moodle_base_url == "" && var.moodle_wwwroot == ""
    error_message = "Staging must explicitly clear demo Moodle addresses."
  }
}
