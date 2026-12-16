PYTHON ?= python

APP_NAME := Crustel
DIST_DIR := dist
BUILD_DIR := build
SPEC_FILE := $(APP_NAME).spec

.PHONY: all build clean check-deps

all: build

check-deps:
	$(PYTHON) -c "import PyInstaller, PySide6.QtWidgets, PIL.Image, numpy, pandas, timm, huggingface_hub, tqdm, torch, torchvision; print('Bundle dependencies OK:', torch.__version__, 'CUDA:', torch.cuda.is_available())"

build: check-deps
	$(PYTHON) -c "import sys; from PyInstaller.__main__ import run; sys.argv = ['pyinstaller', '--noconfirm', '--clean', '$(SPEC_FILE)']; run()"

clean:
	if exist "$(BUILD_DIR)" rmdir /s /q "$(BUILD_DIR)"
	if exist "$(DIST_DIR)" rmdir /s /q "$(DIST_DIR)"
