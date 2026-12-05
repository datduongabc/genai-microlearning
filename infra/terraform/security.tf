# One group per service, and every rule names the one group allowed in. Nothing but the load
# balancer accepts traffic from outside the VPC, and it only from CloudFront.

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_security_group" "alb" {
  name        = "${local.name}-alb"
  description = "Load balancer: traffic from CloudFront only"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "api" {
  name        = "${local.name}-api"
  description = "api tasks"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "worker" {
  name        = "${local.name}-worker"
  description = "worker tasks: no inbound traffic"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "gateway" {
  name        = "${local.name}-gateway"
  description = "llm-gateway tasks"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "db" {
  name        = "${local.name}-db"
  description = "RDS PostgreSQL"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "valkey" {
  name        = "${local.name}-valkey"
  description = "ElastiCache Valkey"
  vpc_id      = aws_vpc.main.id
}

# Every task may call out: ECR, CloudWatch, SSM, the LLM providers and Jev are all on the Internet.
# The ALB only forwards traffic and health checks to the api tasks on port 8000.
resource "aws_vpc_security_group_egress_rule" "all" {
  for_each = {
    api     = aws_security_group.api.id
    worker  = aws_security_group.worker.id
    gateway = aws_security_group.gateway.id
  }
  security_group_id = each.value
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_egress_rule" "alb_to_api" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.api.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  description                  = "alb-to-api"
}

resource "aws_vpc_security_group_ingress_rule" "alb_from_cloudfront" {
  security_group_id = aws_security_group.alb.id
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
  ip_protocol       = "tcp"
  from_port         = local.alb_tls ? 443 : 80
  to_port           = local.alb_tls ? 443 : 80
}

locals {
  # target => sources allowed in, and the port.
  ingress = {
    "api-from-alb"        = { target = aws_security_group.api.id, source = aws_security_group.alb.id, port = 8000 }
    "gateway-from-api"    = { target = aws_security_group.gateway.id, source = aws_security_group.api.id, port = 4000 }
    "gateway-from-worker" = { target = aws_security_group.gateway.id, source = aws_security_group.worker.id, port = 4000 }
    "db-from-api"         = { target = aws_security_group.db.id, source = aws_security_group.api.id, port = 5432 }
    "db-from-worker"      = { target = aws_security_group.db.id, source = aws_security_group.worker.id, port = 5432 }
    "valkey-from-api"     = { target = aws_security_group.valkey.id, source = aws_security_group.api.id, port = 6379 }
  }
}

resource "aws_vpc_security_group_ingress_rule" "service" {
  for_each                     = local.ingress
  security_group_id            = each.value.target
  referenced_security_group_id = each.value.source
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
  description                  = each.key
}
