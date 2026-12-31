# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

# Package from the CPU environment even when a GPU shell is active.
PYTHON := .venv/Scripts/python.exe
export UV_PROJECT_ENVIRONMENT := .venv
ISCC ?= $(LOCALAPPDATA)\Programs\Inno Setup 7\ISCC.exe

APP_NAME := Crustel
DIST_DIR := dist
BUILD_DIR := build
SPEC_FILE := packaging/$(APP_NAME).spec

.PHONY: all build clean check-deps setup.iss installer setup app_version.json

all: build

build: check-deps
	"$(PYTHON)" -m PyInstaller --noconfirm --clean "$(SPEC_FILE)"

setup:
	uv sync --locked
	"$(PYTHON)" scripts/make_version.py

app_version.json:
	"$(PYTHON)" scripts/make_version.py

check-deps:
	"$(PYTHON)" -c "import sys, torch; torch.version.cuda is None or sys.exit(f'CPU PyTorch required for packaging. Found {torch.__version__} in {sys.executable}. Run make setup and retry with make installer.'); import PyInstaller, PySide6.QtWidgets, PIL.Image, numpy, pandas, timm, huggingface_hub, tqdm, torchvision; print('Bundle dependencies OK:', torch.__version__, sys.executable)"

setup.iss: packaging/setup.iss.in scripts/make_version.py scripts/make_setup.py
	"$(PYTHON)" scripts/make_setup.py --dist-dir "$(DIST_DIR)"

installer: build
	"$(PYTHON)" scripts/qt_sources.py
	"$(PYTHON)" scripts/make_setup.py --dist-dir "$(DIST_DIR)"
	"$(ISCC)" -Q build/setup.iss

clean:
	if exist "$(BUILD_DIR)" rmdir /s /q "$(BUILD_DIR)"
	if exist "$(DIST_DIR)" rmdir /s /q "$(DIST_DIR)"
