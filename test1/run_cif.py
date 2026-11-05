#!/usr/bin/env python3
"""Default: interactive GUI. Also supports reproducible noninteractive input."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import uuid
import pipeline_config as cfg

ROOT=Path(__file__).resolve().parent


def main(argv=None):
    parser=argparse.ArgumentParser(description='CIF 建模：无参数启动图形界面，支持文本与关键词向导。')
    source=parser.add_mutually_exclusive_group()
    source.add_argument('--description',type=Path,help='读取指定 txt（支持 UTF-8 / GB18030）')
    source.add_argument('--text',help='直接输入结构描述')
    source.add_argument('--request',type=Path,help='读取界面保存的结构化 input.json')
    source.add_argument('--legacy',action='store_true',help='运行保留的旧文件模式 run_cif_file.py')
    parser.add_argument('--output-dir',type=Path,help='本次输出文件夹；默认建立独立子文件夹')
    parser.add_argument('--no-search',action='store_true',help='关闭有限 PyXtal 搜索')
    parser.add_argument('--mattergen',action='store_true',help='无合格候选时调用已有 MatterGen 后端')
    parser.add_argument('--chemeleon',action='store_true',help='运行可选 Chemeleon 文本生成后端')
    parser.add_argument('--lapidary-full', action='store_true', help='完整实验链路：结构转文字、LLM改写、CLIP/SMACT排序、部分加噪续生成；要求本地权重及零追加反馈轮数')
    parser.add_argument('--lapidary-rounds',type=int,default=0,help='追加的验收反馈轮数；需要 --chemeleon')
    parser.add_argument('--chemeleon-count',type=int,help='每轮 Chemeleon 候选数')
    parser.add_argument('--chemeleon-model',type=Path,help='本地 Chemeleon checkpoint')
    parser.add_argument('--chemeleon-clip-model',type=Path,help='本地 Crystal CLIP checkpoint')
    parser.add_argument('--chemeleon-allow-download',action='store_true',help='明确允许官方模型下载')
    parser.add_argument('--read-only',action='store_true',help='只检查文本读取，保存有效文本、读取报告和 input.json')
    parser.add_argument('--timeout-seconds',type=float,default=cfg.GENERATION_TIMEOUT_SECONDS,help='每轮超时提示间隔，默认1800秒')
    parser.add_argument('--on-timeout',choices=['ask','stop','continue'],default='ask',
                        help='超时处理；ask在终端询问，无交互输入时终止；continue自动延长')
    from llm_converter import add_cli_arguments, config_from_cli
    add_cli_arguments(parser)
    args=parser.parse_args(argv)
    if args.lapidary_full and (not args.chemeleon or args.lapidary_rounds or args.chemeleon_allow_download):
        parser.error('--lapidary-full 需要 --chemeleon、本地权重，且 --lapidary-rounds 为0')
    if args.lapidary_rounds and not args.chemeleon:parser.error('--lapidary-rounds 需要 --chemeleon')
    if args.llm_converter and (args.request or args.legacy):
        parser.error('--llm-converter 用于 --text / --description 输入或图形界面')
    if args.legacy:
        from run_cif_file import main as legacy_main
        return legacy_main()
    if not any([args.description,args.text,args.request]):
        from gui_runtime import prepare_tk_runtime
        prepare_tk_runtime()
        from cif_gui import main as gui_main
        return gui_main(llm_enabled=args.llm_converter, llm_config=config_from_cli(args))
    from modeling_input import parse_text,finalize_request,request_summary
    from input_reading import reading_summary,save_reading_files
    from generation_runtime import run_generation
    try:
        if args.request:
            request=finalize_request(json.loads(args.request.expanduser().read_text(encoding='utf-8')))
        else:
            if args.description:
                raw=args.description.expanduser().read_bytes()
                try:text=raw.decode('utf-8-sig')
                except UnicodeDecodeError:text=raw.decode('gb18030')
            else:text=args.text
            request=parse_text(text,llm=args.llm_converter,llm_config=config_from_cli(args))
        folder=args.output_dir or cfg.OUTPUT_DIR/f"{request['formula']}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        if args.read_only:
            folder=folder.expanduser().resolve();folder.mkdir(parents=True,exist_ok=True)
            report=save_reading_files(request,folder)
            (folder/'input.json').write_text(json.dumps(request,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            (folder/'input.txt').write_text(request.get('original_text') or request_summary(request),encoding='utf-8')
            print(reading_summary(report)+f'\n\n已保存读取检查: {folder}')
            return 0
        for warning in request.get('warnings',[]):
            if warning.startswith('MULTIPLE_FORMULAS:'):print('警告: '+warning,file=sys.stderr,flush=True)
        def timeout_choice(job):
            print(f'建模超时：本轮已超过 {job.timeout_seconds:g} 秒，累计 {job.elapsed:.0f} 秒。',flush=True)
            if args.on_timeout=='continue':
                print(f'按 --on-timeout continue 继续 {job.timeout_seconds:g} 秒。',flush=True)
                return True
            if args.on_timeout=='stop' or not sys.stdin.isatty():
                print('终止建模（无交互输入时默认终止，可用 --on-timeout continue 自动延长）。',flush=True)
                return False
            while True:
                try:answer=input(f'请选择 1. 终止，2. 继续 {job.timeout_seconds:g} 秒 [1/2]: ').strip().lower()
                except EOFError:return False
                if answer in {'1','终止','stop','s'}:return False
                if answer in {'2','继续','continue','c'}:return True
        result=run_generation(request,folder,search=not args.no_search,use_mattergen=args.mattergen,
            lapidary_full=args.lapidary_full,use_chemeleon=args.chemeleon,lapidary_feedback_rounds=args.lapidary_rounds,
            lapidary_llm_config=config_from_cli(args),
            chemeleon_count=args.chemeleon_count,chemeleon_model=str(args.chemeleon_model) if args.chemeleon_model else None,
            chemeleon_clip_model=str(args.chemeleon_clip_model) if args.chemeleon_clip_model else None,
            chemeleon_allow_download=args.chemeleon_allow_download,
            timeout_seconds=args.timeout_seconds,on_timeout=timeout_choice,progress=lambda value:print(value,flush=True))
        if result['status']=='cancelled':
            print(f"建模已终止，输入与读取报告保存在: {result['output_dir']}\n终止记录: {Path(result['output_dir'])/'cancelled.json'}")
            return 2
        if result.get('selection',{}).get('kind')=='geometric_placeholder':
            status='未找到通过验收的结构；仅保存组成占位文件'
        elif result.get('accepted_model_found') is False:
            status='保留输入几何；存在未通过的条件'
        else:
            status='通过已支持的几何约束检查' if result['status']=='success' else '初步模型：部分条件尚未验证'
        print(f"已保存 CIF（{status}）\n{result['output']}\n报告: {Path(result['output']).parent/'report.json'}\n"
              f"候补说明: {result['summary_file']}\n选择理由: {result['selection']['reason']}")
        display=result.get('display',{})
        for key,path in display.get('files',{}).items():print(f'{key}: {path}')
        for error in display.get('errors',[]):print('展示提示: '+error,file=sys.stderr)
        return 0
    except KeyboardInterrupt:
        print('建模已中断，工作进程已停止。',file=sys.stderr)
        return 130
    except Exception as exc:
        print(f'错误: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    from multiprocessing import freeze_support
    freeze_support()
    raise SystemExit(main())
