"""Загрузка и проверка конфигурации процессов."""

from .parser import ConfigParseError, load_config, load_config_yaml

__all__ = ["ConfigParseError", "load_config", "load_config_yaml"]
