# Staging: the same stack as demo at the smallest sizes that still run every service, where a commit
# is deployed and checked before it is promoted to demo (infra/README.md, "Staging"). Applied with
#   ENVIRONMENT=staging infra/scripts/tf.sh apply
# terraform.tfvars (alarm_email) is read too; values here take precedence. The image tag is kept in
# the state, where deploy.sh stores it and tf.sh reads it.

environment = "staging"

api     = { cpu = 512, memory = 1024, min = 1, max = 2 }
worker  = { cpu = 1024, memory = 3072, min = 1, max = 2, pool_size = 4 }
gateway = { cpu = 256, memory = 512, min = 1, max = 2 }

# db.t4g.small (2 GiB): max_connections about 190 with the default parameter group, above the
# 157 that two api, two worker and four renderer tasks can open (checks.tf).
db_instance_class  = "db.t4g.small"
db_max_connections = 190

log_retention_days = 3
# Its own budget, so a staging stack left running warns long before it eats the demo's credit.
monthly_budget_usd = 30

# No direct Gemini fallback until a real gemini-api-key is stored in SSM.
enable_gemini_fallback = false

# Override any local demo Moodle URL in terraform.tfvars so staging never inherits a laptop ngrok tunnel.
moodle_base_url = ""
moodle_wwwroot  = ""
