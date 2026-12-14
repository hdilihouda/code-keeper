# code-keeper: start the project on a new laptop

| Item | Value |
|---|---|
| AWS account | `462803287743` |
| Region | `eu-north-1` |
| GitLab | http://16.192.251.129:8929 |
| GitLab server ID | `i-02bd8c27c8add8ea0` |

## Part 0: Before you leave the old laptop

### Save your code to GitHub
**Why:** your latest commits may exist only on the old laptop.
```bash
cd ~/Desktop/code-keeper
git status
git push origin main
```
Git asks for your username and a new GitHub token. Never put the token inside the URL.

### Copy the SSH key
**Why:** it is the only key that opens the GitLab server, and Terraform uses it too.

Copy these two files to a private USB stick:
```
~/.ssh/gitlab-ec2
~/.ssh/gitlab-ec2.pub
```
**Do not create a new key.** A different key can make Terraform replace things, and you could lose GitLab. Never commit or share the private key.

## Part 1: Prepare the new laptop (once)

### Put back the SSH key
**Why:** SSH refuses a private key that other users can read. Copy both files into `~/.ssh` first.
```bash
mkdir -p ~/.ssh
chmod 700 ~/.ssh
chmod 600 ~/.ssh/gitlab-ec2
```

### Download the project
**Why:** it contains the Terraform, Ansible and application code.
```bash
mkdir -p ~/Desktop && cd ~/Desktop
git clone https://github.com/hdilihouda/code-keeper.git
```

### Add your tools folder to PATH
**Why:** you can install tools without `sudo`. This assumes zsh.
```bash
mkdir -p ~/.local/bin
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

### Install AWS CLI
**Why:** to sign in and control AWS from the terminal.
```bash
cd /tmp
curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o awscliv2.zip
unzip -o awscliv2.zip
./aws/install -i ~/.local/aws-cli -b ~/.local/bin
aws --version
```

### Install Terraform
**Why:** it manages the servers and firewall. Version 1.17.2 is the one your pipeline uses.
```bash
cd /tmp
curl -LO https://releases.hashicorp.com/terraform/1.17.2/terraform_1.17.2_linux_amd64.zip
unzip -o terraform_1.17.2_linux_amd64.zip terraform -d ~/.local/bin
terraform version
```

## Part 2: Start AWS (every work day)

### Sign in
**Why:** gives your terminal temporary credentials. Choose the `code-keeper` project in the browser.
```bash
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CREDENTIAL_EXPIRATION
aws login --region eu-north-1
export AWS_PAGER=""
```

### Check the account
**Why:** to avoid working in the wrong account. It must print `462803287743`.
```bash
aws sts get-caller-identity --query Account --output text
```

### Start the GitLab server
**Why:** a stopped server cannot show GitLab.
```bash
aws ec2 start-instances --region eu-north-1 --instance-ids i-02bd8c27c8add8ea0
aws ec2 wait instance-running --region eu-north-1 --instance-ids i-02bd8c27c8add8ea0
```

### Allow your network
**Why:** the firewall only accepts known addresses, and your IP changes.
```bash
cd ~/Desktop/code-keeper
(
  eval "$(aws configure export-credentials --format env)"
  IP=$(curl -4 -s https://checkip.amazonaws.com)
  cd ansible-gitlab/terraform
  terraform init -input=false -backend-config=backend.hcl
  terraform apply -var "allowed_cidrs=[\"${IP%.*}.0/24\"]"
)
```
Read the plan before typing `yes`. **Stop if it wants to destroy or replace the server.** On a new laptop it may add a local inventory file, which is normal. This command replaces the allowed list, so add your teammate's network if needed.

## Part 3: Use GitLab

### Check that GitLab is ready
**Why:** it needs about 5 minutes to boot. A `502` page means "wait".
```bash
ssh -i ~/.ssh/gitlab-ec2 ubuntu@16.192.251.129 'docker ps'
```
Type `yes` the first time. When `gitlab` shows `healthy`, open http://16.192.251.129:8929 and sign in as `houda`.

### Send a code change to GitLab
**Why:** `main` is protected, so changes go through a merge request. Each GitLab project is one folder of your repository.

This example is for `inventory-app`. Change the name for another project.
```bash
cd ~/Desktop/code-keeper
git add inventory-app
git commit -m "Describe your change"
git subtree split --prefix=inventory-app -b split/inventory-app
git push -o merge_request.create -o merge_request.target=main \
  http://16.192.251.129:8929/code-keeper/inventory-app.git split/inventory-app:my-change
git push origin main
```
In GitLab, wait for the green pipeline, then click **Merge**. Use a new branch name instead of `my-change` each time.

## Part 4: Start staging and production

Do this only if you destroyed them. **They cost credits while they exist.**

1. **Create the infrastructure.** In `infrastructure`, open **Build → Pipelines → New pipeline → main**. *Why:* the apps need the network, databases and services.
2. **Test staging, then click `approve:production`.** *Why:* production should only get checked changes.
3. **Run a pipeline in `inventory-app`, `billing-app` and `api-gateway-app`.** *Why:* this builds and deploys your applications.
4. **Approve production in each app** after `apply:production` is green.

The AWS keys and Snyk token are already stored in GitLab. You don't need them on your laptop.

## Part 5: Finish your work

### Destroy the environments
**Why:** they keep using credits, even if GitLab is stopped. This deletes their data.

In the `infrastructure` pipeline, run `destroy:production` and `destroy:staging`. Wait for green. Keep them if your audit is about to start.

### Stop the GitLab server
**Why:** to save credits. The disk and public IP still cost a little.
```bash
aws ec2 stop-instances --region eu-north-1 --instance-ids i-02bd8c27c8add8ea0
```
**Stop**, never **Terminate**.

## Do not do this

- Don't run `ansible-gitlab/scripts/up.sh` while signed in as admin. It can copy your admin keys into GitLab.
- Don't run `down.sh` unless you want to delete GitLab.
- Don't put passwords, tokens or keys in Git.