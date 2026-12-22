SHELL := cmd.exe
.DEFAULT_GOAL := help
.NOTPARALLEL:

PYTHON ?= python
PORT ?= 18761
JARVIS ?= 1
ASSISTANT ?= 1
HARNESS_ENV ?= ../personal-agent-harness/.docker.env
export HARNESS_ENV

.PHONY: setup
ifeq ($(ASSISTANT),0)
setup: install https
else
setup: install connect https
endif

TARGETS := help install install-dev install-voice connect https run run-local startup start stop restart remove-startup test check
.PHONY: $(TARGETS)

$(TARGETS):
	powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/make.ps1 -Target $@ -Python "$(PYTHON)" -Port $(PORT) -Jarvis $(JARVIS) -Assistant $(ASSISTANT)
