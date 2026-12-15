PYTHON ?= python
PYINSTALLER := $(PYTHON) -m PyInstaller

APP_NAME := Crustel
ENTRY_SCRIPT := crustel_launcher_gui.py
DIST_DIR := dist
BUILD_DIR := build
SPEC_FILE := $(APP_NAME).spec

.PHONY: all build clean check-deps

all: build

check-deps:
	$(PYTHON) -c "import PyInstaller, PIL.Image; print('Build tools OK')"

build: check-deps
	$(PYINSTALLER) --noconfirm --clean --windowed --name $(APP_NAME) --paths . --collect-all PIL --add-data "locales;locales" --add-data "assets;assets" --add-data "cluster_2tier.py;." --add-data "find_similar_images.py;." --hidden-import config_manager --hidden-import app_logic --hidden-import i18n_manager --hidden-import theme_manager --hidden-import ui_panes $(ENTRY_SCRIPT)

clean:
	if exist "$(BUILD_DIR)" rmdir /s /q "$(BUILD_DIR)"
	if exist "$(DIST_DIR)" rmdir /s /q "$(DIST_DIR)"
	if exist "$(SPEC_FILE)" del /q "$(SPEC_FILE)"
