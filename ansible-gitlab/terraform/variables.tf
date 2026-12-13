variable "aws_region" {
  description = "Region of the GitLab host"
  type        = string
  default     = "eu-north-1"
}

variable "instance_type" {
  description = "GitLab needs at least 4 vCPU and 8 GB of memory, plus room for the CI jobs the runners start"
  type        = string
  default     = "m7i-flex.large"
}

variable "root_volume_gb" {
  description = "Disk for GitLab's data, the Docker images and the job containers"
  type        = number
  default     = 60
}

variable "public_key_path" {
  description = "SSH public key Ansible uses to log in as ubuntu"
  type        = string
  default     = "~/.ssh/gitlab-ec2.pub"
}

variable "private_key_path" {
  description = "Matching private key, written into the generated Ansible inventory"
  type        = string
  default     = "~/.ssh/gitlab-ec2"
}

variable "allowed_cidrs" {
  description = "Networks allowed to reach GitLab (web 8929, git over SSH 2224) and SSH (22): the team's public IPs as x.x.x.x/32. Empty: only the IP of the machine running terraform. GitLab is served over plain HTTP, so do not open it to 0.0.0.0/0"
  type        = list(string)
  default     = []
}
