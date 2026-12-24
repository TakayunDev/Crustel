# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

ifndef PYTHON
PYTHON := $(shell uv --no-cache python find)
ifeq ($(PYTHON),)
PYTHON := python
endif
endif
ISCC ?= $(LOCALAPPDATA)\Programs\Inno Setup 7\ISCC.exe

APP_NAME := Crustel
DIST_DIR := dist
BUILD_DIR := build
SPEC_FILE := packaging/$(APP_NAME).spec

.PHONY: all build clean check-deps setup.iss installer setup app_version.json

all: build

.PHONY: setup-gpu build-gpu build-online
setup-gpu: export UV_PROJECT_ENVIRONMENT := .venv-gpu
setup-gpu:
	uv sync --locked --no-group cpu --extra gpu
	".venv-gpu/Scripts/python.exe" -c "import torch, torchvision; assert torch.version.cuda; print(torch.__version__, torch.cuda.is_available())"

build-gpu: setup-gpu
	".venv-gpu/Scripts/python.exe" -m PyInstaller --noconfirm --clean --distpath dist-gpu --workpath build-gpu "$(SPEC_FILE)"

build-online: export CRUSTEL_RUNTIME_DIR := dist
build-online: check-deps setup-gpu
	".venv-gpu/Scripts/python.exe" scripts/build_runtime.py dist
	"$(PYTHON)" scripts/build_runtime.py dist
	"$(PYTHON)" -m PyInstaller --noconfirm --clean "$(SPEC_FILE)"

setup:
	uv sync --locked
	uv run --locked python scripts/make_version.py

app_version.json:
	"$(PYTHON)" scripts/make_version.py

check-deps:
	"$(PYTHON)" -c "import PyInstaller, PySide6.QtWidgets, PIL.Image, numpy, pandas, timm, huggingface_hub, tqdm, torch, torchvision; print('Bundle dependencies OK:', torch.__version__, 'CUDA:', torch.cuda.is_available())"

build: check-deps
	"$(PYTHON)" -c "import sys; from PyInstaller.__main__ import run; sys.argv = ['pyinstaller', '--noconfirm', '--clean', '$(SPEC_FILE)']; run()"

setup.iss: packaging/setup.iss.in scripts/make_version.py scripts/make_setup.py
	"$(PYTHON)" scripts/make_setup.py --dist-dir "$(DIST_DIR)"

installer: build-online setup.iss
	"$(ISCC)" -Q build/setup.iss

clean:
	if exist "$(BUILD_DIR)" rmdir /s /q "$(BUILD_DIR)"
	if exist "$(DIST_DIR)" rmdir /s /q "$(DIST_DIR)"
