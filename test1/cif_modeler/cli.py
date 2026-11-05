"""Small command line entry point for the importable library."""
import argparse


def main():
    from .api import generate, generate_from_file, launch_gui, load_cif
    parser = argparse.ArgumentParser(description='CIF 建模 Python 库：文本生成、参数与结构展示。')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--text')
    source.add_argument('--description', help='TXT 描述路径')
    source.add_argument('--cif', help='读取已有 CIF 并展示参数与结构')
    source.add_argument('--gui', action='store_true', help='打开图形界面')
    parser.add_argument('--output-dir')
    parser.add_argument('--database-dir', help='现有 structures.sqlite 所在目录')
    parser.add_argument('--reference-cif', help='可选可靠参考 CIF；保留其晶格和位点坐标，仅用文本条件核验')
    parser.add_argument('--no-search', action='store_true')
    parser.add_argument('--chemeleon', action='store_true', help='运行可选 Chemeleon 文本生成后端')
    parser.add_argument('--lapidary-full', action='store_true', help='完整实验链路：结构转文字、LLM改写、CLIP/SMACT排序、部分加噪续生成；要求本地权重及零追加反馈轮数')
    parser.add_argument('--lapidary-rounds', type=int, default=0, help='追加的验收反馈轮数；需要 --chemeleon')
    parser.add_argument('--chemeleon-count', type=int, help='每轮 Chemeleon 候选数')
    parser.add_argument('--chemeleon-model', help='本地 Chemeleon checkpoint 路径')
    parser.add_argument('--chemeleon-clip-model', help='本地 Crystal CLIP checkpoint 路径')
    parser.add_argument('--chemeleon-allow-download', action='store_true', help='明确允许官方模型下载')
    parser.add_argument('--show', action='store_true', help='打开离线交互结构图')
    parser.add_argument('--view', action='store_true', help='打开 Crystal Toolkit 晶体查看器（按 Ctrl+C 退出）')
    from ._backend import module
    converter = module('llm_converter')
    converter.add_cli_arguments(parser)
    args = parser.parse_args()
    if args.lapidary_full and (not args.chemeleon or args.lapidary_rounds or args.chemeleon_allow_download):
        parser.error('--lapidary-full 需要 --chemeleon、本地权重，且 --lapidary-rounds 为0')
    if args.lapidary_rounds and not args.chemeleon:
        parser.error('--lapidary-rounds 需要 --chemeleon')
    if args.llm_converter and args.cif:
        parser.error('--llm-converter 需要文本描述，不能用于 --cif')
    if args.gui or not any([args.text, args.description, args.cif]):
        return launch_gui(llm_enabled=args.llm_converter, llm_config=converter.config_from_cli(args))
    if args.cif:
        result = load_cif(args.cif)
        result.export_display(args.output_dir)
    else:
        function = generate_from_file if args.description else generate
        result = function(args.description or args.text, args.output_dir, search=not args.no_search,
                          database_dir=args.database_dir, reference_cif=args.reference_cif, progress=print,
                          lapidary_full=args.lapidary_full, use_chemeleon=args.chemeleon, lapidary_feedback_rounds=args.lapidary_rounds,
                          chemeleon_count=args.chemeleon_count, chemeleon_model=args.chemeleon_model,
                          chemeleon_clip_model=args.chemeleon_clip_model,
                          chemeleon_allow_download=args.chemeleon_allow_download,
                          llm=args.llm_converter, llm_config=converter.config_from_cli(args))
    print(result.summary())
    print('\nCIF:', result.cif_path)
    for key, path in result.files.items(): print(f'{key}: {path}')
    if args.show: result.show()
    if args.view:
        handle=result.view()
        print('Crystal Toolkit:',handle.url,flush=True)
        try:
            while handle._thread.is_alive():handle._thread.join(timeout=.5)
        except KeyboardInterrupt:handle.close()
    return 0
