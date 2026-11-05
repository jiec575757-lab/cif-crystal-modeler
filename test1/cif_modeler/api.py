"""Library API with final-CIF structures and explicit modeling status."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
import uuid

from ._backend import module


@dataclass
class ModelingResult:
    """Generated/loaded CIF, not a claim of a stable or unique crystal phase."""
    cif_path: Path
    report: dict[str, Any] = field(default_factory=dict)
    _structure: Any = field(init=False, repr=False)
    parameters: dict[str, Any] = field(init=False)

    def __post_init__(self):
        self.cif_path = Path(self.cif_path).expanduser().resolve()
        display = module('structure_display')
        self._structure, declared = display.load_structure(self.cif_path)
        tolerance = self.report.get('display', {}).get('symmetry_tolerance', {})
        self.parameters = display.structure_parameters(self._structure, declared=declared, status=self.status,
            symprec=tolerance.get('symprec_A', .01), angle_tolerance=tolerance.get('angle_tolerance_deg', 1.))

    @property
    def status(self):
        return self.report.get('status', 'unverified')

    @property
    def structure(self):
        """A pymatgen Structure copy of the saved CIF; callers may safely edit it."""
        return self._structure.copy()

    @property
    def cif_text(self):
        """Complete saved CIF text, including comments, symmetry loops and sites."""
        return module('structure_display').read_cif_text(self.cif_path)

    @property
    def output_dir(self):
        return self.cif_path.parent

    @property
    def files(self):
        return {key: Path(value) for key, value in self.report.get('display', {}).get('files', {}).items()}

    def summary(self, *, include_sites=True):
        return module('structure_display').format_parameters(self.parameters, include_sites=include_sites)

    def plot(self, *, repeat=(1, 1, 1), show_bonds=True, labels=False, **view_options):
        """Return a Matplotlib Figure for scripts, Tk embedding or notebooks."""
        return module('structure_display').make_figure(self._structure, repeat=repeat,
            show_bonds=show_bonds, labels=labels, status=self.status, **view_options)

    def show(self, *, repeat=(1, 1, 1), show_bonds=True, labels=False, **view_options):
        """Display inline in a notebook, otherwise open the offline HTML viewer."""
        try:
            from IPython import get_ipython
            from IPython.display import Image, display
            shell = get_ipython()
        except ImportError:
            shell = None
        if shell is not None and getattr(shell, 'kernel', None) is not None:
            from io import BytesIO
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            figure = self.plot(repeat=repeat, show_bonds=show_bonds, labels=labels, **view_options)
            FigureCanvasAgg(figure)
            png = BytesIO()
            figure.savefig(png, format='png', dpi=140, facecolor='white')
            display(Image(data=png.getvalue()))
            return figure
        import webbrowser
        path = self.save_html(repeat=repeat, show_bonds=show_bonds, labels=labels, **view_options)
        webbrowser.open(path.as_uri())
        return path

    def view(self, *, repeat=(1, 1, 1), show_bonds=True, labels=False,
             show_polyhedra=True, open_browser=True, **view_options):
        """Start a local Crystal Toolkit viewer; return a handle with url/close().

        From the source directory: pip install '.[viewer]'. The viewer reads the
        saved geometry and never changes the CIF or calls the MP database.
        Keep the returned handle to close the local server when finished.
        """
        return module('crystal_viewer').launch_viewer(self._structure,
            parameters=self.parameters, cif_text=self.cif_text, status=self.status,
            repeat=repeat, show_bonds=show_bonds, labels=labels,
            show_polyhedra=show_polyhedra, open_browser=open_browser, **view_options)

    def save_png(self, path=None, *, repeat=(1, 1, 1), show_bonds=True, labels=False, **view_options):
        return module('structure_display').save_png(self._structure, path or self.files.get('png', self.output_dir / 'structure.png'),
            repeat=repeat, show_bonds=show_bonds, labels=labels, status=self.status, **view_options)

    def save_html(self, path=None, *, repeat=(1, 1, 1), show_bonds=True, labels=False, **view_options):
        return module('structure_display').save_html(self._structure, self.parameters,
            path or self.files.get('html', self.output_dir / 'structure.html'), repeat=repeat, show_bonds=show_bonds,
            labels=labels, cif_text=self.cif_text, **view_options)

    def export_display(self, output_dir=None, *, repeat=(1, 1, 1), show_bonds=True, labels=False, **view_options):
        tolerance = self.parameters['symmetry_tolerance']
        result = module('structure_display').export_display(self.cif_path, output_dir,
            status=self.status, repeat=repeat, show_bonds=show_bonds, labels=labels,
            symprec=tolerance['symprec_A'], angle_tolerance=tolerance['angle_tolerance_deg'], **view_options)
        self.report['display'] = result
        return result


def parse_description(text: str, *, llm=False, llm_config=None) -> dict[str, Any]:
    """Read text with the application's evidence-tracked reader, without modeling."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请输入非空结构描述。')
    return module('modeling_input').parse_text(text, llm=llm, llm_config=llm_config)


def convert_description(text: str, *, config=None) -> dict[str, Any]:
    """Optional LLM extraction; return facts, exact evidence and existing request.

    config is a dict or ConverterConfig. Credentials are environment variables,
    never arguments. Missing configuration falls back with a diagnostic unless
    failure_policy='raise'. No structure is generated by this call.
    """
    return module('llm_converter').convert_description(text, config=config)


def _new_output_dir(request, output_dir):
    if output_dir is not None:
        folder = Path(output_dir).expanduser().resolve()
        # The library never silently replaces a previous job's outputs.
        if folder.exists() and any(folder.iterdir()):
            raise FileExistsError(f'输出目录非空，请选择新的目录: {folder}')
        return folder
    cfg = module('pipeline_config')
    return cfg.OUTPUT_DIR / f"{request['formula']}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"


def generate(text: str, output_dir=None, *, search=True, database_dir=None, reference_cif=None, use_mattergen=False,
             seed=20261013, timeout_seconds=1800, on_timeout: Callable | None = None,
             progress: Callable[[str], None] | None = None, export_visuals=True,
             execution='auto', use_chemeleon=False, lapidary_feedback_rounds=0,
             chemeleon_count=None, chemeleon_model=None, chemeleon_clip_model=None,
             chemeleon_allow_download=False, lapidary_full=False, llm=False, llm_config=None) -> ModelingResult:
    """Generate from prose with the existing constraints/candidate policy.

    execution='auto' uses the killable spawn worker in a script. In Jupyter it
    uses the synchronous engine, because multiprocessing cannot safely import
    an interactive __main__. 'inprocess' has no hard wall-clock cancellation;
    'worker' enforces timeout_seconds (terminate unless on_timeout returns True).
    Windows and spawn scripts should put calls under if __name__ == '__main__'.
    """
    return generate_from_request(parse_description(text, llm=llm, llm_config=llm_config), output_dir, search=search,
        database_dir=database_dir, reference_cif=reference_cif, use_mattergen=use_mattergen, seed=seed,
        timeout_seconds=timeout_seconds, on_timeout=on_timeout, progress=progress,
        export_visuals=export_visuals, execution=execution, use_chemeleon=use_chemeleon,
        lapidary_feedback_rounds=lapidary_feedback_rounds, chemeleon_count=chemeleon_count,
        chemeleon_model=chemeleon_model, chemeleon_clip_model=chemeleon_clip_model,
        chemeleon_allow_download=chemeleon_allow_download, lapidary_full=lapidary_full,
        lapidary_llm_config=llm_config)


def generate_from_file(txt_path, output_dir=None, **options) -> ModelingResult:
    raw = Path(txt_path).expanduser().read_bytes()
    try: text = raw.decode('utf-8-sig')
    except UnicodeDecodeError: text = raw.decode('gb18030')
    return generate(text, output_dir, **options)


def generate_from_request(request, output_dir=None, *, search=True, database_dir=None, reference_cif=None, use_mattergen=False,
                          seed=20261013, timeout_seconds=1800, on_timeout=None, progress=None,
                          export_visuals=True, execution='auto', use_chemeleon=False,
                          lapidary_feedback_rounds=0, chemeleon_count=None, chemeleon_model=None,
                          chemeleon_clip_model=None, chemeleon_allow_download=False, lapidary_full=False,
                          lapidary_llm_config=None) -> ModelingResult:
    """Use input.json/the same request dictionary as the GUI keyword wizard."""
    if execution not in {'auto', 'worker', 'inprocess'}:
        raise ValueError('execution 应为 auto、worker 或 inprocess。')
    if lapidary_full and (not use_chemeleon or lapidary_feedback_rounds or chemeleon_allow_download):
        raise ValueError('完整实验链路要求 use_chemeleon=True、零追加反馈轮数及本地权重。')
    request = deepcopy(request)
    if reference_cif is not None:
        reference_path = Path(reference_cif).expanduser().resolve()
        if not reference_path.is_file():
            raise FileNotFoundError(f'参考 CIF 不存在: {reference_path}')
        request['reference_cif'] = str(reference_path)
    elif request.get('reference_cif'):
        request['reference_cif'] = str(Path(request['reference_cif']).expanduser().resolve())
    request = module('modeling_input').finalize_request(request)
    folder = _new_output_dir(request, output_dir)
    options = {'search': search, 'use_mattergen': use_mattergen, 'seed': seed,
               'use_chemeleon': use_chemeleon, 'lapidary_feedback_rounds': lapidary_feedback_rounds,
               'lapidary_full': lapidary_full,
               'lapidary_llm_config': lapidary_llm_config,
               'chemeleon_count': chemeleon_count, 'chemeleon_model': chemeleon_model,
               'chemeleon_clip_model': chemeleon_clip_model,
               'chemeleon_allow_download': chemeleon_allow_download,
               'database_root': Path(database_dir).expanduser().resolve() if database_dir is not None else None,
               'reference_cif': request.get('reference_cif'),
               'export_visuals': export_visuals}
    if execution == 'auto':
        import __main__
        source = getattr(__main__, '__file__', None)
        execution = 'worker' if source and not str(source).startswith('<') else 'inprocess'
        try:
            from IPython import get_ipython
            if getattr(get_ipython(), 'kernel', None) is not None: execution = 'inprocess'
        except ImportError: pass
    if execution == 'worker':
        report = module('generation_runtime').run_generation(request, folder, progress=progress,
            timeout_seconds=timeout_seconds, on_timeout=on_timeout, **options)
        if report['status'] == 'cancelled':
            raise TimeoutError(f"建模已终止: {report['reason']}；诊断保存在 {report['output_dir']}")
    else:
        if on_timeout is not None:
            raise ValueError('on_timeout 需要 execution="worker"；inprocess 不具备硬超时中断。')
        report = module('modeling_engine').generate_request(request, folder, progress=progress,
            mattergen_timeout_seconds=timeout_seconds, **options)
    return ModelingResult(Path(report['output']), report)


def load_cif(cif_path) -> ModelingResult:
    """Inspect/plot an existing CIF. Its validation status is 'unverified'."""
    return ModelingResult(Path(cif_path))


def launch_gui(*, llm_enabled=False, llm_config=None):
    """Open the same text/keyword GUI in the library's Python environment."""
    return module('cif_gui').main(llm_enabled=llm_enabled, llm_config=llm_config)
