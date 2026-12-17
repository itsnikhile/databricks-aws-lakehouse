# Makefile — developer commands
.PHONY: help install lint format test tf-fmt tf-validate bundle-validate bundle-deploy clean

AWS_ACCOUNT_ID ?=

help:
	@echo "make install          Install Python dev dependencies"
	@echo "make lint             ruff + black --check + terraform fmt -check"
	@echo "make format           Auto-format Python and Terraform"
	@echo "make test             Unit tests (local PySpark, needs Java 17) with coverage gate"
	@echo "make tf-validate      terraform init -backend=false && validate (dev)"
	@echo "make bundle-validate  databricks bundle validate (needs AWS_ACCOUNT_ID=...)"
	@echo "make bundle-deploy    databricks bundle deploy -t dev"

install:
	pip install -r requirements-dev.txt

lint:
	ruff check src databricks mlflow tests
	black --check src databricks mlflow tests
	terraform fmt -check -recursive terraform/

format:
	ruff check --fix src databricks mlflow tests
	black src databricks mlflow tests
	terraform fmt -recursive terraform/

test:
	pytest --cov --cov-report=term-missing --cov-fail-under=90

tf-validate:
	cd terraform/environments/dev && terraform init -backend=false && terraform validate

bundle-validate:
	databricks bundle validate -t dev --var aws_account_id=$(AWS_ACCOUNT_ID)

bundle-deploy:
	databricks bundle deploy -t dev --var aws_account_id=$(AWS_ACCOUNT_ID)

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .ruff_cache .coverage htmlcov coverage.xml dist build *.egg-info
