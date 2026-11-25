image_tag   = "latest"
task_cpu    = 256
task_memory = 512

autoscaling_min_capacity    = 1
autoscaling_max_capacity    = 4
cpu_target_percent          = 60
gateway_requests_per_target = 600

# HTTPS with your own domain (optional). Without them the load balancer uses
# a self-signed certificate on its DNS name.
# domain_name     = "app.example.com"
# route53_zone_id = "Z0123456789ABCDEFGHIJ"
