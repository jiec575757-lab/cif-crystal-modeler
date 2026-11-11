#!/usr/bin/env python3
"""上传包运行检查；--generate 额外验证 NaCl 的实际 CIF 回读。"""
from pathlib import Path
import argparse
import json
import os
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generate', action='store_true')
    args = parser.parse_args()
    site = Path(__file__).resolve().parents[1]
    app = site / 'app'
    os.chdir(app)
    sys.path.insert(0, str(app))
    os.environ.setdefault('MPLBACKEND', 'Agg')
    os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
    import numpy
    import pyxtal
    import spglib
    import plotly
    from pymatgen.core import Structure
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    from cif_modeler import web
    from structure_database import retrieve
    from modeling_input import reader_model

    # 模型为项目随包携带的可信文件，不加载用户上传的 joblib。
    reader = app / 'models/text_reader/field_reader.joblib'
    if not reader.is_file():
        raise FileNotFoundError(reader)
    if reader_model() is None:
        raise RuntimeError('随包文本读取模型加载失败。')
    # 这份库包含 Cu/Fm-3m；NaCl 用于下方生成测试，不假设库中收录了 NaCl。
    rows = retrieve('Cu', space_group=225, root=app / 'database', limit=1)
    if not rows:
        raise RuntimeError('上传库中没有找到 Cu / SG225 参考结构。')
    structure = Structure.from_file(rows[0]['standard_cif'])
    group = SpacegroupAnalyzer(structure, symprec=.01, angle_tolerance=1).get_space_group_number()
    assert group == 225, group
    print(f'核心依赖及网页模块导入正常；Cu 参考 CIF 可读取；实际空间群 {group}。')

    if args.generate:
        from cif_modeler import generate
        from pymatgen.core import Composition
        from pymatgen.analysis.local_env import MinimumDistanceNN
        output = site / 'outputs/server_smoke_nacl'
        result = generate(
            'NaCl is rock salt structured and crystallizes in the cubic Fm-3m space group (No. 225). '
            'Each Na atom is surrounded by six Cl atoms in an octahedron. '
            'Each Cl atom is surrounded by six Na atoms in an octahedron.',
            output, search=False, database_dir=app / 'database', progress=print)
        actual = Structure.from_file(result.cif_path)
        detected = SpacegroupAnalyzer(actual, symprec=.01, angle_tolerance=1).get_space_group_number()
        assert actual.composition.element_composition.reduced_composition == Composition('NaCl'), actual.composition
        assert detected == 225, detected
        neighbor = MinimumDistanceNN(tol=.1)
        coordination = [len(neighbor.get_nn_info(actual, i)) for i in range(len(actual))]
        assert set(coordination) == {6}, coordination
        report = {'formula': actual.composition.reduced_formula, 'actual_space_group': detected,
                  'coordination_numbers': coordination, 'engine_status': result.status,
                  'cif': str(result.cif_path), 'scope': 'one NaCl deployment smoke case; not general accuracy'}
        (output / 'server_readback.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
