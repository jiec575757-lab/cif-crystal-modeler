"""No-console entry point for the bundled Windows runtime."""
import multiprocessing
from pathlib import Path
import sys


APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
APP_NAME = 'CIF晶体结构建模软件'


def main():
    import ctypes
    from datetime import datetime
    import os
    import traceback
    from platform_runtime import data_folder

    data = data_folder(APP)
    logs = data / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f'session_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}.log'
    with path.open('w', encoding='utf-8', buffering=1) as stream:
        sys.stdout = sys.stderr = stream
        print('CIF Builder Windows', sys.version, 'log:', path)
        try:
            os.chdir(APP)
            if '--self-test' in sys.argv[1:]:
                import windows_selftest
                report = windows_selftest.run()
                ctypes.windll.user32.MessageBoxW(None,
                    '安装自检通过：文本读取、空间群、事实重建、完整 CIF 复制、显示设置、Crystal Toolkit 本地服务和取消均通过。\n报告：' + str(report),
                    APP_NAME + ' V1.0 · 自检完成', 0x40)
                return 0
            import run_cif
            return run_cif.main(sys.argv[1:])
        except Exception:
            traceback.print_exc()
            ctypes.windll.user32.MessageBoxW(None,
                '程序遇到错误，详细信息已保存到：\n' + str(path) + '\n请将此日志与输入文本一起提供给测试负责人。',
                APP_NAME + ' V1.0 · 启动或自检失败', 0x10)
            return 1


if __name__ == '__main__':
    multiprocessing.freeze_support()
    raise SystemExit(main())
