#!/usr/bin/env python3
"""Run from outside the checkout, with a wheel installed in a separate venv."""
import argparse
from datetime import datetime
import hashlib
from importlib import metadata
import json
from pathlib import Path
import sys

from packaging.requirements import Requirement
from PIL import Image
from pymatgen.core import Lattice, Structure
from pymatgen.io.cif import CifWriter

import cif_modeler
from cif_modeler import generate, generate_from_file, load_cif, parse_description
from cif_modeler._engine import modeling_input, pipeline_config
from cif_modeler._engine.input_reading import STANDARD_EXAMPLE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--sample-txt', required=True)
    args = parser.parse_args()
    out = Path(args.output_dir).resolve(); out.mkdir(parents=True, exist_ok=True)
    checks = []

    def check(name, condition):
        assert condition, name
        checks.append(name)

    check('导入已安装包而非源码回退', 'site-packages' in cif_modeler.__file__ and
          modeling_input.__name__.startswith('cif_modeler._engine.'))
    check('模型核心没有创建顶层模块别名', 'modeling_engine' not in sys.modules and 'pipeline_config' not in sys.modules)
    check('安装版数据路径在可写用户目录', 'site-packages' not in str(pipeline_config.DATA_DIR))
    check('内置轻量读取模型可加载', modeling_input.reader_model() is not None)
    satisfied = []; conflicts = []
    for raw in metadata.requires('cif-modeler'):
        req = Requirement(raw)
        if req.marker and not req.marker.evaluate():
            continue
        try:
            version = metadata.version(req.name)
            (satisfied if req.specifier.contains(version) else conflicts).append(f'{req.name}=={version}')
        except metadata.PackageNotFoundError:
            conflicts.append(f'{req.name} missing')
    check('测试环境满足声明依赖版本', not conflicts)

    nacl = generate(STANDARD_EXAMPLE, out / 'NaCl_worker', search=False,
                    database_dir=out / 'empty_database', execution='worker', timeout_seconds=120)
    check('安装版 spawn 进程真实生成 NaCl', nacl.status == 'success' and nacl.cif_path.is_file())
    check('NaCl 晶格与空间群正确回读', abs(nacl.parameters['lattice']['a'] - 5.64) < 1e-8 and
          nacl.parameters['inferred_space_group']['number'] == 225 and nacl.parameters['num_sites'] == 8)
    check('生成后五种参数与图像文件齐全', len(nacl.files) == 5 and all(p.is_file() for p in nacl.files.values()))
    runtime = json.loads((nacl.output_dir / 'runtime.json').read_text())
    check('工作进程完成后正确退出', runtime['status'] == 'complete' and not runtime['worker_alive'])

    double = generate_from_file(args.sample_txt, out / 'Sr2MnSbO6', search=False,
                               database_dir=out / 'empty_database', execution='inprocess')
    check('安装版 TXT 接口生成双钙钛矿', double.parameters['formula'] == 'Sr2MnSbO6' and
          double.parameters['num_sites'] == 40 and double.parameters['inferred_space_group']['number'] == 225)
    check('双钙钛矿展示导出完成', double.report['display']['status'] == 'complete')
    double.save_png(out / 'Sr2MnSbO6/structure_2x2x2.png', repeat=(2, 2, 2))
    double.save_html(out / 'Sr2MnSbO6/structure_2x2x2.html', repeat=(2, 2, 2))
    unknown = generate('化学式: NaCl；其他信息未知。', out / 'unknown', search=False,
                       database_dir=out / 'empty_database', execution='inprocess', export_visuals=False)
    check('缺失条件仍保留初步模型与未知项', unknown.status == 'preliminary' and
          'space_group' in unknown.report['unknown_fields'])
    check('独立文本读取接口包含组成', parse_description('NaCl 岩盐 空间群225')['formula'] == 'NaCl')

    mixed = Structure(Lattice.from_parameters(4.2, 5.3, 6.4, 81, 94, 107),
                      [{'Na': .5, 'K': .5}, 'Cl'], [[.1, .2, .3], [.65, .75, .85]])
    mixed_path = out / 'mixed_triclinic.cif'
    mixed_path.write_text(str(CifWriter(mixed)), encoding='utf-8')
    before = hashlib.sha256(mixed_path.read_bytes()).hexdigest()
    loaded = load_cif(mixed_path); loaded.export_display(out / 'mixed_display')
    check('已有 CIF 保留混合占据与斜晶格', not loaded.parameters['ordered'] and
          loaded.parameters['num_sites'] == 2 and abs(loaded.parameters['lattice']['gamma'] - 107) < 1e-8)
    check('结构展示保持原 CIF 文件不变', hashlib.sha256(mixed_path.read_bytes()).hexdigest() == before)
    check('已有 CIF 不被误标为建模通过', loaded.status == 'unverified')
    for result in (nacl, double):
        with Image.open(result.files['png']) as image:
            check(f'{result.parameters["formula"]} PNG可解码且尺寸合格', image.width > 800 and image.height > 600)
        html = result.files['html'].read_text(encoding='utf-8')
        check(f'{result.parameters["formula"]} HTML内嵌图形脚本', 'plotly.js' in html and '<script src=' not in html)

    report = {'passed': True, 'checked_at': datetime.now().isoformat(), 'checks': checks,
              'check_count': len(checks), 'python': sys.version, 'package_path': cif_modeler.__file__,
              'package_version': cif_modeler.__version__, 'data_dir': str(pipeline_config.DATA_DIR),
              'dependency_versions': satisfied, 'model_statuses': {'NaCl': nacl.status, 'Sr2MnSbO6': double.status,
                                                                 'missing_information': unknown.status},
              'scope': 'Linux 隔离虚拟环境复用已装科学计算依赖，项目外导入已安装 wheel；未测试原生 Windows。'}
    (out / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
