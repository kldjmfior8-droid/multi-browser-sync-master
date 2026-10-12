"""Persistent UTF-8 diagnostics outside the installed program directory."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path


def create_app_logger(log_dir=None):
    if log_dir is None:
        local_data = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
        log_dir = local_data / 'MultiBrowserSyncMaster' / 'logs'
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / 'app.log'
    logger = logging.Logger('MultiBrowserSyncMaster', level=logging.INFO)
    handler = RotatingFileHandler(log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
    logger.addHandler(handler)
    return logger, log_path


def format_sync_failure(success_count, failures, log_path=None):
    details = '\n\n'.join(f'{index}. {target}\n   {reason}'
                          for index, (target, reason) in enumerate(failures, 1))
    result = f'成功: {success_count} 个，失败: {len(failures)} 个。\n\n失败详情：\n{details}'
    if log_path:
        result += f'\n\n详细日志：{log_path}'
    return result
