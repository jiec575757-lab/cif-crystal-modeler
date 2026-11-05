#!/usr/bin/env python3
"""Exercise the installed visual API from outside the project checkout."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys

from PIL import Image

import cif_modeler
from cif_modeler import load_cif
from cif_modeler._engine import structure_display


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--cif',required=True)
    parser.add_argument('--output-dir',required=True)
    args=parser.parse_args()
    out=Path(args.output_dir).resolve();out.mkdir(parents=True,exist_ok=True)
    checks=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)

    check('项目外导入已安装 beta.4',cif_modeler.__version__=='0.1.0b4' and 'site-packages' in cif_modeler.__file__)
    check('使用私有展示引擎，未创建顶层别名',structure_display.__name__=='cif_modeler._engine.structure_display' and 'structure_display' not in sys.modules)
    path=Path(args.cif).resolve();before=hashlib.sha256(path.read_bytes()).hexdigest()
    result=load_cif(path)
    check('安装版提供完整 CIF 原文',result.cif_text==path.read_text(encoding='utf-8'))
    check('参数保留原始晶胞及占据',result.parameters['num_sites']==40 and result.parameters['inferred_space_group']['number']==225)
    options={'element_styles':{'Mn':{'size':1.,'color':'#ff8800'},'Sb':{'size':.8,'color':'#4266c7'},
                              'O':{'size':.45,'color':'#ee3838'},'Sr':{'size':.6,'color':'#2ca997'}},
             'bond_width':1.5,'show_polyhedra':True,'polyhedra_centers':['Mn','Sb'],
             'polyhedra_neighbors':['O'],'polyhedra_opacity':.4}
    fig=result.plot(**options)
    try:
        scene=fig.cif_scene
        check('安装版绘制两种六配位八面体',{(p['center_species'],p['coordination']) for p in scene['polyhedra']}=={('Mn',6),('Sb',6)})
        check('安装版包含完整周期壳层',any(a.get('polyhedron_vertex_copy') for a in scene['atoms']))
        check('原子样式已透传到图形',scene['view_options']['element_styles']['O']['size']==.45)
    finally:fig.clear()
    report=result.export_display(out/'display',**options)
    check('五种展示文件齐全且渲染完成',report['status']=='complete' and len(result.files)==5 and all(p.is_file() for p in result.files.values()))
    with Image.open(result.files['png']) as img:check('多面体 PNG 可解码',img.width>800 and img.height>600)
    html=result.files['html'].read_text()
    metadata=json.loads(re.search(r'<script id="cif-view-settings" type="application/json">(.*?)</script>',html,re.S).group(1))
    check('HTML 与 PNG 共用设置',metadata['view_options']==report['view_options'] and metadata['polyhedra_count']==len(scene['polyhedra']))
    check('离线 HTML 含完整 CIF、复制控件和三角面','id="full-cif"' in html and 'id="copy-cif"' in html and '"type":"mesh3d"' in html and '<script src=' not in html)
    check('已有 CIF 与 Structure 不被显示设置修改',hashlib.sha256(path.read_bytes()).hexdigest()==before and result.structure.volume==512.)
    import webbrowser
    from unittest.mock import patch
    with patch('webbrowser.open',return_value=True) as browser:
        check('show 透传样式且复用导出位置',result.show(**options)==result.files['html'] and browser.call_count==1)
    info={'passed':True,'checked_at':datetime.now().isoformat(),'check_count':len(checks),'checks':checks,
          'package_version':cif_modeler.__version__,'package_path':cif_modeler.__file__,
          'polyhedra_count':metadata['polyhedra_count'],'python':sys.version,
          'scope':'Ubuntu 项目外 python -I 验证已安装 wheel；独立 venv 复用本机科学依赖，未测试原生 Windows。'}
    (out/'verification.json').write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
