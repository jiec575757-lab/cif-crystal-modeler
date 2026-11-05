"""Install the wheel, then run this file or import the same API in your script."""
from pathlib import Path

from cif_modeler import generate_from_file


DESCRIPTION_FILE = Path(__file__).resolve().parent / 'generated_txt/Sr2MnSbO6.txt'
OUTPUT_DIR = None  # 自动创建新目录；也可改成自己的新目录
DATABASE_DIR = None  # 可改成已有 structures.sqlite 所在目录
SHOW_STRUCTURE = True
VIEW_OPTIONS = {
    'element_styles': {
        'Mn': {'size': 1.0, 'color': '#ff8800'},
        'Sb': {'size': .8, 'color': '#4266c7'},
        'O': {'size': .45, 'color': '#ee3838'},
        'Sr': {'size': .6, 'color': '#2ca997'},
    },
    'bond_width': 1.5,
    'show_polyhedra': True,
    'polyhedra_centers': ['Mn', 'Sb'],
    'polyhedra_neighbors': ['O'],
    'polyhedra_cutoff': None,
    'polyhedra_opacity': .4,
}


def main():
    result = generate_from_file(DESCRIPTION_FILE, output_dir=OUTPUT_DIR,
                                database_dir=DATABASE_DIR, progress=print)
    print(result.summary())
    print('CIF:', result.cif_path)
    print('完整 CIF 原文:\n', result.cif_text)
    result.export_display(**VIEW_OPTIONS)
    print('展示文件:', result.files)
    if SHOW_STRUCTURE:
        result.show(**VIEW_OPTIONS)
    return result


if __name__ == '__main__':
    main()
