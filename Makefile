.PHONY: install run test samples docker
install:
	pip install -r requirements-dev.txt
run:
	python run.py
test:
	python -m pytest -q
samples:
	python -m app.cli export-samples --count 3
docker:
	docker compose up --build
