#!/usr/bin/env python3
"""Interactive Chinese CIF model builder. Runs without editing source paths."""
if __name__=='__main__':
    from gui_runtime import prepare_tk_runtime
    prepare_tk_runtime()

from copy import deepcopy
from datetime import datetime
import itertools
import json
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont
from tkinter import colorchooser, filedialog, ttk

import gui_copy as messagebox
from gui_copy import CopyableLabel, install_copy_support
from gui_theme import COLORS, apply_theme, panel, scroll_frame

from modeling_catalog import GEOMETRIES, prototype_choices
from input_reading import STANDARD_EXAMPLE, STRUCTURE_INFORMATION_PROMPT, reading_summary, save_reading_files
from generation_runtime import GenerationJob
from llm_converter import ConverterConfig
import pipeline_config as cfg

ROOT = Path(__file__).resolve().parent
UNKNOWN = '未知'
APP_VERSION = 'V1.0'


class CifApp:
    def __init__(self, root, *, llm_enabled=False, llm_config=None):
        self.root=root;root.title(f'CIF晶体结构建模软件 {APP_VERSION}');root.geometry('1200x850');root.minsize(760,600)
        families=set(tkfont.families(root))
        self.font_family=next((name for name in ['Microsoft YaHei UI','Microsoft YaHei','Noto Sans CJK SC','WenQuanYi Micro Hei','DejaVu Sans'] if name in families),'sans-serif')
        apply_theme(root,self.font_family)
        install_copy_support(root)
        self.request=None;self.environment_index=0;self.environment_values={};self.busy=False;self.job=None
        self.last_result=None;self.root.protocol('WM_DELETE_WINDOW',self.close)
        self.viewer_handles=[];self.viewer_starting=False
        self.llm_enabled=bool(llm_enabled)
        self.llm_config=llm_config or ConverterConfig.from_env()
        if isinstance(self.llm_config,dict):self.llm_config=ConverterConfig(**self.llm_config)
        self._conversion_token=0
        self._build_shell()
        self.show_home()

    def _build_shell(self):
        self.sidebar=tk.Frame(self.root,bg=COLORS['sidebar'],width=210)
        self.sidebar.pack(side='left',fill='y');self.sidebar.pack_propagate(False)
        brand=tk.Frame(self.sidebar,bg=COLORS['sidebar']);brand.pack(fill='x',padx=20,pady=(27,28))
        mark=tk.Canvas(brand,width=30,height=34,bg=COLORS['sidebar'],highlightthickness=0)
        mark.pack(side='left',padx=(0,10))
        mark.create_polygon(15,2,28,10,28,25,15,33,2,25,2,10,outline=COLORS['text'],fill='',width=1.5)
        for points in [(2,10,15,18,28,10),(15,18,15,33),(15,2,15,18)]:
            mark.create_line(*points,fill=COLORS['text'],width=1.3)
        CopyableLabel(brand,text='CIF 建模',font=(self.font_family,14,'bold')).pack(side='left')
        self.sidebar_buttons={}
        for key,label,action in [('home','＋  新建模型',self.show_home),
                                 ('text','文本建模',self.show_text),
                                 ('keywords','关键词向导',self.new_keywords),
                                 ('result','建模结果',self._return_to_result)]:
            button=tk.Button(self.sidebar,text=label,command=lambda a=action:self._navigate(a),
                font=(self.font_family,10),anchor='w',padx=16,pady=10,
                bg=COLORS['sidebar'],fg=COLORS['text'],bd=0,relief='flat',
                activebackground=COLORS['hover'],activeforeground=COLORS['text'],
                disabledforeground='#A8ABA1',highlightthickness=0,cursor='hand2')
            button.pack(fill='x',padx=12,pady=2)
            button.bind('<Enter>',lambda e,b=button,k=key:self._nav_hover(b,k,True))
            button.bind('<Leave>',lambda e,b=button,k=key:self._nav_hover(b,k,False))
            self.sidebar_buttons[key]=button
        self.workflow_host=tk.Frame(self.sidebar,bg=COLORS['sidebar'])
        self.workflow_host.pack(fill='x',padx=25,pady=(30,0))
        bottom=tk.Frame(self.sidebar,bg=COLORS['sidebar']);bottom.pack(side='bottom',fill='x',padx=20,pady=20)
        for label,action in [('输出文件夹',self._open_workspace),('结构描述清单',self.show_information_prompt)]:
            tk.Button(bottom,text=label,command=action,anchor='w',font=(self.font_family,9),
                bg=COLORS['sidebar'],fg=COLORS['muted'],bd=0,pady=6,
                activebackground=COLORS['hover'],highlightthickness=0,cursor='hand2').pack(fill='x')
        CopyableLabel(bottom,text='本地结构工作台  ·  '+APP_VERSION,font=(self.font_family,8),
                      foreground=COLORS['muted']).pack(fill='x',pady=(18,0))
        self.main_area=ttk.Frame(self.root);self.main_area.pack(side='left',fill='both',expand=True)
        top=self.shell_header=ttk.Frame(self.main_area,padding=(30,15));top.pack(fill='x')
        self.breadcrumb=CopyableLabel(top,text='工作台 / 新建模型',foreground=COLORS['muted'],font=(self.font_family,9))
        self.breadcrumb.pack(side='left',fill='x',expand=True)
        self.shell_status=CopyableLabel(top,text='本地工作区',foreground=COLORS['accent'],font=(self.font_family,9))
        self.shell_status.pack(side='right')
        ttk.Separator(self.main_area).pack(fill='x')
        self.container=ttk.Frame(self.main_area,padding=(30,24,30,20));self.container.pack(fill='both',expand=True)
        self._sidebar_key='home';self._compact=False;self._short=False
        self.root.bind('<Configure>',self._responsive_shell,add='+')

    def _responsive_shell(self,event):
        if event.widget is not self.root:return
        compact=event.width<1050
        if compact!=self._compact:
            self._compact=compact
            self.sidebar.configure(width=158 if compact else 210)
        short=event.height<720
        if short!=self._short or compact!=getattr(self,'_layout_compact',None):
            self._short=short;self._layout_compact=compact
            self._apply_page_layout()

    def _apply_page_layout(self):
        short=self._short
        self.container.configure(padding=(18,12,18,12) if short else
                                 (18,18,18,16) if self._compact else (30,24,30,20))
        self.shell_header.configure(padding=(30,9 if short else 15))
        if not hasattr(self,'page_heading'):return
        self.page_heading.configure(font=(self.font_family,20 if short else 23,'bold'))
        if short and self._page_title=='建模结果':self.page_heading.pack_forget()
        elif not self.page_heading.winfo_manager():
            self.page_heading.pack(fill='x',anchor='w',pady=(0,4 if short else 8),before=self.body)
        else:self.page_heading.pack_configure(pady=(0,4 if short else 8))
        if self.page_subtitle is not None:
            if short:self.page_subtitle.pack_forget()
            elif not self.page_subtitle.winfo_manager():
                self.page_subtitle.pack(fill='x',anchor='w',pady=(0,22),before=self.body)
        if short:self.workflow_host.pack_forget()
        elif not self.workflow_host.winfo_manager():
            self.workflow_host.pack(fill='x',padx=25,pady=(30,0))
        identity=getattr(self,'identity_panel',None)
        if identity is not None and identity.winfo_exists():
            identity.configure(pady=10 if short else 14)
            identity.pack_configure(pady=(0,8 if short else 14))

    def _nav_hover(self,button,key,over):
        if str(button.cget('state'))!='disabled':
            button.configure(bg=COLORS['selected'] if key==self._sidebar_key else COLORS['hover'] if over else COLORS['sidebar'])

    def _navigate(self,action):
        if self.busy:return
        if self._sidebar_key=='text' and hasattr(self,'text_widget') and self.text_widget.winfo_exists():
            self.text_value=self.text_widget.get('1.0','end-1c')
            self.reference_cif=self.reference_cif_var.get().strip()
        action()

    def _return_to_result(self):
        if self.last_result and self.last_result.get('output'):
            self.request=deepcopy(self.result_request);self.show_result(self.last_result)

    def _open_workspace(self):
        result=self.last_result or {}
        path=Path(result['output']).parent if result.get('output') else cfg.OUTPUT_DIR
        Path(path).mkdir(parents=True,exist_ok=True);self.open_folder(path)

    def _sync_sidebar(self,title):
        if title.startswith(('1 /','2 /','3 /','4 /','5 /','6 /')):key='keywords'
        elif title in ('粘贴结构描述','正在转换结构描述'):key='text'
        elif title=='选择建模方式':key='home'
        elif title=='建模结果':key='result'
        else:key='text' if (self.request or {}).get('input_mode')=='text' else 'keywords'
        self._sidebar_key=key
        running=title=='正在建模'
        for name,button in self.sidebar_buttons.items():
            enabled=not running and (name!='result' or bool(self.last_result and self.last_result.get('output')))
            button.configure(state='normal' if enabled else 'disabled',
                             bg=COLORS['selected'] if name==key else COLORS['sidebar'])
        self.breadcrumb.configure(text='工作台 / '+{'home':'新建模型','text':'文本建模','keywords':'关键词向导','result':'建模结果'}[key])
        self.shell_status.configure(text='正在计算' if running else '本地工作区')
        for child in self.workflow_host.winfo_children():child.destroy()
        if key=='keywords' and title[:1].isdigit():
            current=int(title[0]);CopyableLabel(self.workflow_host,text='填写进度',foreground=COLORS['muted'],font=(self.font_family,9)).pack(fill='x',pady=(0,12))
            for index,label in enumerate(('化学式','结构原型','空间群','局部配位','连接与网络','长度尺度'),1):
                CopyableLabel(self.workflow_host,text=f'{index:02d}   {label}',font=(self.font_family,9),
                    foreground=COLORS['accent'] if index==current else COLORS['muted']).pack(fill='x',pady=7)

    def close(self):
        if self.busy:
            self.stop_generation(show_review=False)
        for handle in self.viewer_handles:
            handle.close()
        self.root.destroy()

    def page(self,title,subtitle=''):
        self._conversion_token+=1
        if getattr(self,'converter_window',None) is not None and self.converter_window.winfo_exists():
            self.converter_window.destroy()
        if getattr(self,'settings_window',None) is not None and self.settings_window.winfo_exists():
            self.settings_window.destroy()
        if getattr(self,'structure_figure',None) is not None:
            self.structure_figure.clear();self.structure_figure=None
        for child in self.container.winfo_children():child.destroy()
        self._sync_sidebar(title)
        self.root.title(f'CIF晶体结构建模软件 {APP_VERSION} · '+title)
        self._page_title=title;self.identity_panel=None
        self.page_heading=CopyableLabel(self.container,text=title,font=(self.font_family,23,'bold'))
        self.page_heading.pack(fill='x',anchor='w',pady=(0,8))
        self.page_subtitle=None
        if subtitle:
            self.page_subtitle=CopyableLabel(self.container,text=subtitle,wraplength=1100,justify='left',foreground=COLORS['muted'])
            self.page_subtitle.pack(fill='x',anchor='w',pady=(0,22))
        self.body=ttk.Frame(self.container)
        self.navigation=ttk.Frame(self.container);self.navigation.pack(side='bottom',fill='x',pady=(14,0))
        self.body.pack(fill='both',expand=True)
        self._apply_page_layout()

    def buttons(self,next_action,next_label='下一步',back=None):
        if back:ttk.Button(self.navigation,text='上一步',command=back).pack(side='left')
        ttk.Button(self.navigation,text=next_label+'  →',command=next_action,style='Primary.TButton').pack(side='right')

    def scroll_body(self):
        return scroll_frame(self.body)

    def show_home(self):
        self.page('选择建模方式')
        host=self.scroll_body()
        CopyableLabel(host,text='从描述开始，构建晶体结构。',font=(self.font_family,27,'bold'),wraplength=1000).pack(fill='x',pady=(20,12))
        CopyableLabel(host,text='粘贴一段结构描述，或跟随向导填写已知条件。',foreground=COLORS['muted'],wraplength=900).pack(fill='x',pady=(0,32))
        cards=ttk.Frame(host);cards.pack(fill='x');cards.columnconfigure((0,1),weight=1,uniform='input')
        input_cards=[]
        for column,(number,title,description,button,action) in enumerate([
            ('01','文本建模','中文、英文或混合描述。\n自动提取化学式、对称性与配位信息。','输入结构描述',self.show_text),
            ('02','关键词向导','从化学式开始，逐项填写。\n结构原型、空间群与未知条件均可选择。','逐步填写条件',self.new_keywords)]):
            card=panel(cards,padding=24);card.grid(row=0,column=column,sticky='nsew',padx=(0,10) if column==0 else (10,0))
            input_cards.append(card)
            CopyableLabel(card,text=number,foreground=COLORS['muted'],font=(self.font_family,10)).pack(fill='x',pady=(0,22))
            CopyableLabel(card,text=title,font=(self.font_family,17,'bold')).pack(fill='x',pady=(0,10))
            CopyableLabel(card,text=description,foreground=COLORS['muted'],wraplength=520).pack(fill='x',pady=(0,25))
            ttk.Button(card,text=button+'  →',command=action,style='Primary.TButton' if column==0 else 'TButton').pack(anchor='w')
        def layout_cards(event):
            for index,card in enumerate(input_cards):
                if event.width<700:card.grid_configure(row=index,column=0,columnspan=2,padx=0,pady=(0,14))
                else:card.grid_configure(row=0,column=index,columnspan=1,padx=(0,10) if index==0 else (10,0),pady=0)
        cards.bind('<Configure>',layout_cards)
        example=ttk.Frame(host);example.pack(fill='x',pady=(28,18))
        CopyableLabel(example,text='先试一个简单结构',foreground=COLORS['muted'],font=(self.font_family,9)).pack(side='left')
        ttk.Button(example,text='NaCl · 岩盐 · Fm-3m  ↗',style='Quiet.TButton',command=self.use_quick_example).pack(side='left',padx=12)
        ttk.Separator(host).pack(fill='x',pady=(12,18))
        CopyableLabel(host,text='每次建模独立保存 CIF、候选与核验报告。\n条件不足的结果会标注为初步模型；未通过验收的几何会单独说明。',
                      foreground=COLORS['muted'],font=(self.font_family,9),wraplength=1000).pack(fill='x')
        CopyableLabel(self.navigation,text='支持文本文件导入  ·  CIF 参数与原文  ·  周期配位多面体',foreground=COLORS['muted'],font=(self.font_family,9)).pack(fill='x')

    def use_quick_example(self):
        self.text_value='NaCl is rock salt structured and crystallizes in the cubic Fm-3m space group (No. 225). Na is bonded to six Cl atoms in NaCl6 octahedra. Cl is bonded to six Na atoms in ClNa6 octahedra. The Na-Cl bond length is 2.82 Å.'
        self.show_text()

    def show_text(self):
        previous=getattr(self,'text_value','')
        self.page('粘贴结构描述','支持中文、英文和混合描述。先输入化学式，补充你已知的结构条件。')
        self.input_notebook=ttk.Notebook(self.body);self.input_notebook.pack(fill='both',expand=True)
        editor=ttk.Frame(self.input_notebook,padding=(0,12,0,0))
        options=ttk.Frame(self.input_notebook,padding=(0,16,0,0))
        example=ttk.Frame(self.input_notebook,padding=18)
        self.input_notebook.add(editor,text='结构描述');self.input_notebook.add(options,text='参考与语言模型');self.input_notebook.add(example,text='标准示例')
        toolbar=ttk.Frame(editor);toolbar.pack(fill='x',pady=(0,10))
        ttk.Button(toolbar,text='导入 TXT…',command=self.load_text,style='Quiet.TButton').pack(side='left')
        ttk.Button(toolbar,text='结构信息清单 ↗',command=self.show_information_prompt,style='Quiet.TButton').pack(side='right')
        field=ttk.Frame(editor);field.pack(fill='both',expand=True)
        self.text_widget=tk.Text(field,wrap='word',font=(self.font_family,12),undo=True,exportselection=False,height=8,spacing1=2,spacing3=5)
        scrollbar=ttk.Scrollbar(field,command=self.text_widget.yview);scrollbar.pack(side='right',fill='y')
        self.text_widget.configure(yscrollcommand=scrollbar.set);self.text_widget.pack(fill='both',expand=True)
        self.text_widget.insert('1.0',previous)
        CopyableLabel(editor,text='可直接粘贴文献式描述；未知项会在下一步列出。',foreground=COLORS['muted'],font=(self.font_family,9)).pack(fill='x',pady=(10,0))
        CopyableLabel(example,text='标准结构描述',font=(self.font_family,15,'bold')).pack(fill='x',pady=(0,15))
        CopyableLabel(example,text=STANDARD_EXAMPLE.strip(),justify='left',wraplength=830,font=(self.font_family,10)).pack(fill='x',anchor='w')
        def insert_example():
            self.text_widget.delete('1.0','end');self.text_widget.insert('1.0',STANDARD_EXAMPLE.strip());self.input_notebook.select(editor);self.text_widget.focus_set()
        ttk.Button(example,text='将示例填入编辑器',command=insert_example).pack(anchor='w',pady=20)
        ttk.Button(example,text='查看完整结构信息清单',command=self.show_information_prompt,style='Quiet.TButton').pack(anchor='w')
        CopyableLabel(options,text='参考结构',font=(self.font_family,14,'bold')).pack(fill='x',pady=(0,8))
        CopyableLabel(options,text='可选。提供可靠 CIF 后，保留其晶格与坐标，并用文字逐项核验。',foreground=COLORS['muted'],wraplength=1000).pack(fill='x',pady=(0,12))
        reference_row=ttk.Frame(options);reference_row.pack(fill='x',pady=(0,24))
        self.reference_cif_var=tk.StringVar(value=getattr(self,'reference_cif',''))
        ttk.Entry(reference_row,textvariable=self.reference_cif_var).pack(side='left',fill='x',expand=True,padx=(0,8))
        ttk.Button(reference_row,text='选择 CIF…',command=self.pick_reference_cif).pack(side='left')
        ttk.Button(reference_row,text='清除',command=lambda:self.reference_cif_var.set(''),style='Quiet.TButton').pack(side='left',padx=(6,0))
        ttk.Separator(options).pack(fill='x',pady=(0,22))
        CopyableLabel(options,text='语言模型转换器',font=(self.font_family,14,'bold')).pack(fill='x',pady=(0,10))
        converter_row=ttk.Frame(options);converter_row.pack(fill='x')
        self.llm_enabled_var=tk.BooleanVar(value=self.llm_enabled)
        ttk.Checkbutton(converter_row,text='大语言模型转换（实验）',variable=self.llm_enabled_var,
                        command=lambda:setattr(self,'llm_enabled',self.llm_enabled_var.get())).pack(side='left')
        ttk.Button(converter_row,text='模型设置…',command=self.show_converter_settings).pack(side='left',padx=8)
        CopyableLabel(options,text='默认关闭。启用后将原文发送到所配置的模型服务，提取结果仍需通过本地核验。',foreground=COLORS['muted'],wraplength=1000).pack(fill='x',pady=(10,0))
        self.buttons(self.read_text,next_label='提取并核对条件',back=self.show_home)
        self.text_widget.focus_set()

    def show_information_prompt(self):
        previous=getattr(self,'information_window',None)
        if previous is not None and previous.winfo_exists():
            previous.lift();return
        window=tk.Toplevel(self.root);window.title('结构描述信息清单');window.geometry('790x620')
        window.transient(self.root);window.minsize(540,380)
        self.information_window=window
        content=ttk.Frame(window,padding=14);content.pack(fill='both',expand=True)
        bar=ttk.Scrollbar(content,orient='vertical');bar.pack(side='right',fill='y')
        text=tk.Text(content,wrap='word',font=(self.font_family,11),exportselection=False,
                     padx=8,pady=8,yscrollcommand=bar.set)
        text.pack(fill='both',expand=True);bar.configure(command=text.yview)
        text.insert('1.0',STRUCTURE_INFORMATION_PROMPT);text.configure(state='disabled')
        self.information_text=text
        footer=ttk.Frame(window,padding=(14,0,14,12));footer.pack(fill='x')
        def copy_all():
            window.clipboard_clear();window.clipboard_append(text.get('1.0','end-1c'))
        ttk.Button(footer,text='复制全部',command=copy_all).pack(side='left')
        ttk.Button(footer,text='关闭',command=window.destroy).pack(side='right')
        text.focus_set()

    def load_text(self):
        path=filedialog.askopenfilename(title='选择结构描述',filetypes=[('文本文件','*.txt'),('所有文件','*')],parent=self.root)
        if not path:return
        try:
            raw=Path(path).read_bytes()
            try:text=raw.decode('utf-8-sig')
            except UnicodeDecodeError:text=raw.decode('gb18030')
            self.text_widget.delete('1.0','end');self.text_widget.insert('1.0',text)
        except Exception as exc:messagebox.showerror('读取失败',str(exc),parent=self.root)

    def pick_reference_cif(self):
        path=filedialog.askopenfilename(title='选择可靠参考 CIF',
            filetypes=[('CIF 文件','*.cif'),('所有文件','*')],parent=self.root)
        if path:
            self.reference_cif=path
            if hasattr(self,'reference_cif_var'):self.reference_cif_var.set(path)

    def read_text(self):
        from modeling_input import parse_text
        self.text_value=self.text_widget.get('1.0','end').strip()
        self.reference_cif=self.reference_cif_var.get().strip()
        self.llm_enabled=self.llm_enabled_var.get()
        if self.llm_enabled:
            self.start_text_conversion();return
        try:request=parse_text(self.text_value)
        except Exception as exc:
            messagebox.showerror('无法识别输入',str(exc),parent=self.root);return
        self.accept_text_request(request)

    def accept_text_request(self,request):
        self.request=request
        self.request['reference_cif']=self.reference_cif or None
        diagnosis=self.request.get('formula_diagnostics',{})
        if diagnosis.get('multiple'):
            messagebox.showwarning('识别到多个化学式',
                '按原文顺序识别到: '+', '.join(item['formula'] for item in diagnosis['candidates'])+
                '\n本次采用第一个: '+self.request['formula']+'。\n请在确认页核对属于该材料的条件。',parent=self.root)
        self.review_back=self.show_text;self.show_review()

    def start_text_conversion(self):
        import queue
        import threading
        self.page('正在转换结构描述','模型提取字段后仍需通过本地校验。返回可忽略本次结果；连接将在超时后结束。')
        progress=ttk.Progressbar(self.body,mode='indeterminate');progress.pack(fill='x',pady=24);progress.start()
        CopyableLabel(self.body,text='模型: '+(self.llm_config.model or '未配置')+'；原文和已有解析条件会保留。').pack(anchor='w')
        ttk.Button(self.navigation,text='返回（忽略结果）',command=self.show_text).pack(side='left')
        token=self._conversion_token;results=queue.Queue()
        text=self.text_value;config=self.llm_config
        def convert():
            from modeling_input import parse_text
            try:results.put((parse_text(text,llm=True,llm_config=config),None))
            except Exception as exc:results.put((None,str(exc)))
        def poll():
            if token!=self._conversion_token:return
            try:request,error=results.get_nowait()
            except queue.Empty:
                self.root.after(100,poll);return
            progress.stop()
            if error:
                self.show_text();messagebox.showerror('转换失败',error,parent=self.root);return
            self.accept_text_request(request)
        threading.Thread(target=convert,daemon=True,name='cif-llm-converter').start()
        self.root.after(100,poll)

    def show_converter_settings(self):
        previous=getattr(self,'converter_window',None)
        if previous is not None and previous.winfo_exists():previous.lift();return
        window=tk.Toplevel(self.root);self.converter_window=window
        window.title('大语言模型转换设置');window.geometry('740x385');window.transient(self.root)
        body=ttk.Frame(window,padding=16);body.pack(fill='both',expand=True);body.columnconfigure(1,weight=1)
        fields=[('模型名称','model'),('API 根地址（含 /v1）','base_url'),('密钥环境变量名','api_key_env'),
                ('连接/读取超时（秒）','timeout_seconds'),('结构化输出格式','response_format'),('调用失败处理','failure_policy')]
        values={key:tk.StringVar(value=str(getattr(self.llm_config,key))) for _,key in fields}
        for i,(title,key) in enumerate(fields):
            CopyableLabel(body,text=title).grid(row=i,column=0,sticky='w',padx=(0,12),pady=5)
            choices={'response_format':['json_schema','json_object'],'failure_policy':['fallback','raise']}.get(key)
            widget=ttk.Combobox(body,textvariable=values[key],values=choices,state='readonly') if choices else ttk.Entry(body,textvariable=values[key])
            widget.grid(row=i,column=1,sticky='ew',pady=5)
        CopyableLabel(body,text='填写环境变量名，不填写密钥。fallback 保留本地解析；raise 停止转换。\n设置仅保存在本次会话中，转换器默认关闭。',wraplength=690).grid(row=6,column=0,columnspan=2,sticky='w',pady=12)
        def save():
            from dataclasses import replace
            try:
                data={key:var.get().strip() for key,var in values.items()}
                data['timeout_seconds']=float(data['timeout_seconds'])
                config=replace(self.llm_config,**data).checked()
            except (ValueError,TypeError) as exc:
                messagebox.showerror('设置无效',str(exc),parent=window);return
            self.llm_config=config;window.destroy()
        ttk.Button(body,text='保存设置',command=save).grid(row=7,column=1,sticky='e')

    def new_keywords(self):
        self.request=None;self.environment_values={};self.length_draft={};self.show_formula()

    def show_formula(self):
        self.page('1 / 6 · 化学式与组成','支持 1–10 种元素，例如 CuCl、Sr2MnSbO6、Ca(OH)2。小数计量将尝试用有序晶胞表示。')
        self.formula_var=tk.StringVar(value=self.request['formula'] if self.request else '')
        CopyableLabel(self.body,text='化学式').pack(anchor='w')
        entry=ttk.Entry(self.body,textvariable=self.formula_var,font=(self.font_family,18));entry.pack(fill='x',pady=15);entry.focus_set()
        self.buttons(self.save_formula,back=self.show_home)

    def save_formula(self):
        from modeling_input import empty_request, validate_formula
        try:
            formula,_=validate_formula(self.formula_var.get())
            if not self.request or self.request['formula']!=formula:
                self.request=empty_request(formula);self.environment_values={}
            self.request['input_mode']='keywords';self.show_prototype()
        except Exception as exc:messagebox.showerror('化学式无效',str(exc),parent=self.root)

    def show_prototype(self):
        choices=prototype_choices();self.prototype_lookup={q['label']:q['key'] for q in choices}
        self.page('2 / 6 · 结构类型或原型',f'提供 {len(choices)-1} 个命名 / AFLOW 原型。参考化学式只说明原型来源；不兼容的计量不会被改成该参考的组成。')
        self.prototype_search=tk.StringVar();CopyableLabel(self.body,text='筛选原型（中文名称、英文名称或 AFLOW 编号）').pack(anchor='w')
        ttk.Entry(self.body,textvariable=self.prototype_search).pack(fill='x',pady=8)
        self.prototype_var=tk.StringVar(value=next((q['label'] for q in choices if q['key']==self.request.get('prototype')),choices[0]['label']))
        self.prototype_box=ttk.Combobox(self.body,textvariable=self.prototype_var,state='readonly',values=list(self.prototype_lookup),height=22)
        self.prototype_box.pack(fill='x',pady=14)
        self.prototype_search.trace_add('write',lambda *_:self.prototype_box.configure(values=[q['label'] for q in choices if
            q['key'] is None or self.prototype_search.get().lower() in q['label'].lower()]))
        CopyableLabel(self.body,text='选择“未知”时，程序会比较同组成参考与简单原型。选择的原型若与空间群不符，将在报告中说明。',wraplength=830).pack(fill='x',anchor='w',pady=15)
        self.buttons(self.save_prototype,back=self.show_formula)

    def save_prototype(self):
        self.request['prototype']=self.prototype_lookup.get(self.prototype_var.get());self.show_space_group()

    def show_space_group(self):
        self.page('3 / 6 · 空间群','输入国际空间群编号 1–230，或符号（例如 R3m、Fm-3m）。不知道时选择未知。')
        self.sg_unknown=tk.BooleanVar(value=self.request.get('space_group') is None)
        self.sg_var=tk.StringVar(value=str(self.request.get('space_group') or ''))
        ttk.Checkbutton(self.body,text='未知 / 搜索对称性',variable=self.sg_unknown,command=self.toggle_sg).pack(anchor='w',pady=15)
        self.sg_entry=ttk.Entry(self.body,textvariable=self.sg_var,font=(self.font_family,16));self.sg_entry.pack(fill='x',pady=15)
        self.toggle_sg();self.buttons(self.save_space_group,back=self.show_prototype)

    def toggle_sg(self):self.sg_entry.configure(state='disabled' if self.sg_unknown.get() else 'normal')

    def save_space_group(self):
        from modeling_input import parse_space_group
        try:
            self.request['space_group']=None if self.sg_unknown.get() else parse_space_group(self.sg_var.get())
            self.environment_index=0;self.show_environment()
        except Exception as exc:messagebox.showerror('空间群无效',str(exc),parent=self.root)

    def show_environment(self):
        center=self.request['elements'][self.environment_index];n=len(self.request['elements'])
        self.page(f'4 / 6 · 局部配位 · {center} ({self.environment_index+1}/{n})',
            '逐项填写这个中心原子周围的邻居数。空白表示未知，0 表示没有；同种元素的周期邻居也可填写。每种元素默认采用同一环境。')
        values=self.environment_values.get(center,{});self.neighbor_vars={}
        frame=self.scroll_body()
        for e in self.request['elements']:
            row=ttk.Frame(frame);row.pack(fill='x',pady=5)
            row.columnconfigure(0,weight=1)
            CopyableLabel(row,text=f'{center} 周围的 {e} 原子数',width=18).grid(row=0,column=0,sticky='ew')
            var=tk.StringVar(value=values.get(e,''));self.neighbor_vars[e]=var
            ttk.Entry(row,textvariable=var,width=9).grid(row=0,column=1,padx=10)
            CopyableLabel(row,text='未知，或 0–64',foreground=COLORS['muted'],font=(self.font_family,9)).grid(row=0,column=2,sticky='w')
            var.trace_add('write',lambda *_:self.update_geometry())
        self.cn_label=CopyableLabel(frame);self.cn_label.pack(fill='x',anchor='w',pady=15)
        self.geometry_label=CopyableLabel(frame);self.geometry_label.pack(fill='x',anchor='w')
        self.geometry_var=tk.StringVar(value=values.get('_geometry',UNKNOWN))
        self.geometry_box=ttk.Combobox(frame,textvariable=self.geometry_var,state='readonly',height=16)
        self.geometry_box.pack(fill='x',pady=12);self.update_geometry()
        CopyableLabel(frame,text='未知邻居数不会自动当作 0。两种方向的配位数可以不同；若明确填写后违反化学计量互易关系，会在确认页提示。',wraplength=790).pack(fill='x',anchor='w',pady=12)
        self.buttons(self.save_environment,back=self.previous_environment)

    def update_geometry(self):
        from modeling_input import parse_count
        try:values=[parse_count(v.get()) for v in self.neighbor_vars.values()]
        except ValueError:self.cn_label.configure(text='请填写整数或未知。');return
        total=sum(v for v in values if v is not None);complete=all(v is not None for v in values)
        self.cn_label.configure(text=f'总配位数: {total}' if complete else f'已知邻居合计: {total}；其他邻居未知')
        low=complete and total<4
        self.geometry_label.configure(text='局部几何（低配位，不询问多面体）' if low else '局部几何 / 多面体（可选择未知或不形成规则多面体）')
        options=[UNKNOWN,'不形成规则多面体']+[v[0] for v in GEOMETRIES.values() if (v[1]==total if complete else True)]
        self.geometry_box.configure(values=options)
        if self.geometry_var.get() not in options:self.geometry_var.set(UNKNOWN)

    def save_environment(self):
        from modeling_input import set_environment
        center=self.request['elements'][self.environment_index]
        values={e:v.get().strip() for e,v in self.neighbor_vars.items()};values['_geometry']=self.geometry_var.get()
        try:
            updated=deepcopy(self.request)
            updated['sites']=[s for s in updated['sites'] if s['label']!=center]
            shape=next((k for k,v in GEOMETRIES.items() if v[0]==self.geometry_var.get()),None)
            if self.geometry_var.get()=='不形成规则多面体':shape='none'
            set_environment(updated,center,{e:v for e,v in values.items() if not e.startswith('_')},shape)
            self.request=updated
            self.environment_values[center]=values
            self.environment_index+=1
            if self.environment_index==len(self.request['elements']):self.show_connections()
            else:self.show_environment()
        except Exception as exc:messagebox.showerror('配位信息无效',str(exc),parent=self.root)

    def previous_environment(self):
        if self.environment_index==0:self.show_space_group()
        else:self.environment_index-=1;self.show_environment()

    def show_connections(self):
        self.page('5 / 6 · 多面体连接与网络','仅对已指定多面体的中心询问连接。共同配体必须明确；几何未知时可跳过，程序将保留未知状态。')
        frame=self.scroll_body();self.connection_vars=[]
        poly=[s for s in self.request['sites'] if s.get('shape') in GEOMETRIES and GEOMETRIES[s['shape']][1]>=4 and s['shape']!='square_planar']
        for a,b in itertools.combinations_with_replacement(poly,2):
            ea,eb=a['element'],b['element']
            ligands=[e for e in self.request['elements'] if a.get('neighbor_elements',{}).get(e,1)>0 and b.get('neighbor_elements',{}).get(e,1)>0]
            if not ligands:continue
            box=ttk.LabelFrame(frame,text=f'{ea} 为中心的多面体 ↔ {eb} 为中心的多面体',padding=8);box.pack(fill='x',pady=6)
            ligand=tk.StringVar(value=ligands[0] if len(ligands)==1 else UNKNOWN)
            mode=tk.StringVar(value=UNKNOWN)
            previous=next((q for q in self.request['sharing'] if q.get('center_element')==ea and q['partner_element']==eb),None)
            if previous:
                ligand.set(previous['ligand'])
                selected=[zh for zh,en in [('共角','corner-sharing'),('共边','edge-sharing'),('共面','face-sharing')] if en in previous['counts'] and previous['counts'][en]!=0]
                mode.set(' + '.join(selected) if selected else '不连接')
            CopyableLabel(box,text='共用的配体').pack(side='left')
            ttk.Combobox(box,textvariable=ligand,values=[UNKNOWN,*ligands],state='readonly',width=10).pack(side='left',padx=8)
            ttk.Combobox(box,textvariable=mode,values=[UNKNOWN,'不连接','共角','共边','共面','共角 + 共边','共边 + 共面','共角 + 共面','共角 + 共边 + 共面'],state='readonly',width=23).pack(side='left',padx=8)
            self.connection_vars.append((ea,eb,ligand,mode))
        if not self.connection_vars:CopyableLabel(frame,text='当前没有明确的多面体连接对象，此项保留未知。').pack(anchor='w',pady=15)
        CopyableLabel(frame,text='整体原子连接网络').pack(anchor='w',pady=(20,6))
        self.dimension_var=tk.StringVar(value={0:'孤立单元',1:'链 / 一维',2:'层 / 二维',3:'三维网络'}.get(self.request.get('graph_dimension'),UNKNOWN))
        ttk.Combobox(frame,textvariable=self.dimension_var,values=[UNKNOWN,'孤立单元','链 / 一维','层 / 二维','三维网络'],state='readonly').pack(fill='x')
        CopyableLabel(frame,text='多面体连接网络与整体原子网络可能有不同维度。这里填写整体网络；精确连接数暂不在向导中询问。',wraplength=790).pack(fill='x',anchor='w',pady=12)
        self.buttons(self.save_connections,back=self.back_to_last_environment)

    def back_to_last_environment(self):self.environment_index=len(self.request['elements'])-1;self.show_environment()

    def save_connections(self):
        sharing=[]
        for a,b,ligand,mode in self.connection_vars:
            if mode.get()==UNKNOWN:continue
            if ligand.get()==UNKNOWN:
                messagebox.showerror('配体未指定',f'请指定 {a} 与 {b} 多面体共享的配体，或把连接方式设为未知。',parent=self.root);return
            counts={}
            for zh,en in [('角','corner-sharing'),('边','edge-sharing'),('面','face-sharing')]:
                if mode.get()=='不连接':counts[en]=0
                elif zh in mode.get():counts[en]=None
            sharing.append({'center_element':a,'partner_element':b,'ligand':ligand.get(),'counts':counts})
        self.request['sharing']=sharing
        dimension={ '孤立单元':0,'链 / 一维':1,'层 / 二维':2,'三维网络':3 }.get(self.dimension_var.get())
        if dimension is None:self.request.pop('graph_dimension',None)
        else:self.request['graph_dimension']=dimension
        self.show_lengths()

    def show_lengths(self):
        self.page('6 / 6 · 长度尺度','可以逐项填写晶格、键长、体积或密度；空白 / 未知均允许。默认长度单位 Å。')
        frame=self.scroll_body();self.lattice_vars={};self.bond_vars=[]
        metric=self.request.get('lattice') or {}
        CopyableLabel(frame,text='晶格参数（输入的是常规胞；空间群确定的依赖参数自动补齐）').pack(anchor='w',pady=8)
        row=ttk.Frame(frame);row.pack(fill='x')
        for index,k in enumerate(['a','b','c','alpha','beta','gamma']):
            row.columnconfigure(index%3,weight=1)
            box=ttk.Frame(row);box.grid(row=index//3,column=index%3,sticky='ew',padx=(0,14),pady=(3,10))
            CopyableLabel(box,text={'alpha':'α','beta':'β','gamma':'γ'}.get(k,k)).pack(anchor='w',pady=(0,4))
            var=tk.StringVar(value=str(metric.get(k,'')));self.lattice_vars[k]=var
            ttk.Entry(box,textvariable=var,width=8).pack(fill='x')
        self.length_unit=tk.StringVar(value='Å');ttk.Combobox(frame,textvariable=self.length_unit,values=['Å','nm','pm'],state='readonly',width=8).pack(anchor='w',pady=8)
        CopyableLabel(frame,text='晶格允许相对偏差（%，未知采用 2%）').pack(anchor='w')
        self.lattice_tol=tk.StringVar(value='2');ttk.Entry(frame,textvariable=self.lattice_tol,width=10).pack(anchor='w',pady=5)
        for a,b in itertools.combinations_with_replacement(self.request['elements'],2):
            box=ttk.Frame(frame);box.pack(fill='x',pady=3)
            box.columnconfigure(1,weight=1)
            CopyableLabel(box,text=f'{a}–{b} 键长 / 范围',width=18).grid(row=0,column=0,sticky='w')
            old=next((s.get('bond_ranges',{}).get(b) for s in self.request['sites'] if s['element']==a),None)
            value=tk.StringVar(value='–'.join(f'{v:g}' for v in old) if old else '');ttk.Entry(box,textvariable=value,width=16).grid(row=0,column=1,sticky='ew',padx=(8,16))
            CopyableLabel(box,text='如 2.31–2.34',foreground=COLORS['muted'],font=(self.font_family,9)).grid(row=0,column=2,sticky='w')
            self.bond_vars.append((a,b,value))
        CopyableLabel(frame,text='键长允许绝对偏差（同上长度单位；未知采用 0.08 Å）').pack(anchor='w',pady=(12,0))
        self.bond_tol=tk.StringVar(value='0.08');ttk.Entry(frame,textvariable=self.bond_tol,width=10).pack(anchor='w',pady=5)
        scale=self.request.get('length_constraints',{})
        self.lattice_tol.set(str(scale.get('lattice_relative_tolerance',.02)*100))
        self.bond_tol.set(str(scale.get('bond_tolerance',.08)))
        self.volume_var=tk.StringVar(value=str(scale.get('volume',{}).get('value','')))
        self.density_var=tk.StringVar(value=str(scale.get('density',{}).get('value','')));self.scale_tol=tk.StringVar(value='5')
        for label,var in [('常规胞体积 (Å³)',self.volume_var),('密度 (g/cm³)',self.density_var),('体积 / 密度允许相对偏差 (%)',self.scale_tol)]:
            box=ttk.Frame(frame);box.pack(fill='x',pady=4);CopyableLabel(box,text=label,width=34).pack(side='left');ttk.Entry(box,textvariable=var,width=18).pack(side='left')
        self.buttons(self.save_lengths,next_label='查看输入并生成',back=self.show_connections)

    def save_lengths(self):
        import re, math
        from modeling_input import upsert_site, finalize_request
        from pymatgen.core import Lattice
        def number(value,positive=True):
            v=value.strip()
            if v in ['',UNKNOWN]:return None
            n=float(v)
            if not math.isfinite(n) or (positive and n<=0):raise ValueError('数值必须是有限的正数。')
            return n
        try:
            factor={'Å':1.,'nm':10.,'pm':.01}[self.length_unit.get()];metric={}
            for k,var in self.lattice_vars.items():
                v=number(var.get())
                if v is not None:metric[k]=v*factor if k in ['a','b','c'] else v
            sg=self.request.get('space_group')
            if sg and metric:
                if sg>=195:
                    if 'a' in metric:metric.setdefault('b',metric['a']);metric.setdefault('c',metric['a'])
                    for k in ['alpha','beta','gamma']:metric.setdefault(k,90.)
                elif 75<=sg<=194:
                    if 'a' in metric:metric.setdefault('b',metric['a'])
                    metric.setdefault('alpha',90.);metric.setdefault('beta',90.);metric.setdefault('gamma',90. if sg<143 else 120.)
                elif 16<=sg<=74:
                    for k in ['alpha','beta','gamma']:metric.setdefault(k,90.)
                elif 3<=sg<=15:metric.setdefault('alpha',90.);metric.setdefault('gamma',90.)
            if metric:
                probe={'a':5.,'b':5.,'c':5.,'alpha':90.,'beta':90.,'gamma':90.,**metric}
                if any(not 0<probe[k]<180 for k in ['alpha','beta','gamma']) or Lattice.from_parameters(**probe).volume<=0:
                    raise ValueError('晶格角度或体积无效。')
            updated=deepcopy(self.request);updated['lattice']=metric or None;scale={}
            lattice_tol=number(self.lattice_tol.get())
            if lattice_tol is not None:scale['lattice_relative_tolerance']=lattice_tol/100
            bond_tol=number(self.bond_tol.get())
            if bond_tol is not None:scale['bond_tolerance']=bond_tol*factor
            # Revisiting this page replaces the previous length constraints.
            for s in updated['sites']:s.pop('bond_ranges',None)
            for a,b,var in self.bond_vars:
                if var.get().strip() in ['',UNKNOWN]:continue
                parts=re.split(r'\s*(?:-|–|~|至)\s*',var.get().strip())
                if len(parts) not in [1,2]:raise ValueError('键长请填写一个数值或一个范围。')
                lengths=[number(x)*factor for x in parts]
                if len(lengths)==1:lengths*=2
                if lengths[0]>lengths[1]:raise ValueError('键长范围的下限不能大于上限。')
                s=upsert_site(updated,a);s.setdefault('bond_ranges',{})[b]=lengths;s['bond_interval_only']=True
            tolerance=(number(self.scale_tol.get()) or 5)/100
            for key,var in [('volume',self.volume_var),('density',self.density_var)]:
                value=number(var.get())
                if value is not None:scale[key]={'value':value,'relative_tolerance':tolerance,
                    'unit':'Å3' if key=='volume' else 'g/cm3','basis':'conventional_cell' if key=='volume' else 'bulk'}
            updated['length_constraints']=scale;self.request=finalize_request(updated)
            self.review_back=self.show_lengths;self.show_review()
        except Exception as exc:messagebox.showerror('长度尺度无效',str(exc),parent=self.root)

    def show_review(self):
        from modeling_input import request_summary
        # Preserve selected backends and paths when returning from a result,
        # a cancelled run, or another wizard step.
        previous={name:getattr(self,name).get() for name in (
            'output_var','search_var','mattergen_var','chemeleon_var','lapidary_rounds_var',
            'lapidary_full_var','chemeleon_model_var','chemeleon_clip_var') if hasattr(self,name)}
        self.page('确认建模信息','先核对已读取条件、缺失项和待核验原句。生成后会报告实际空间群与候补假设。')
        identity=panel(self.body,padding=14);identity.pack(fill='x',pady=(0,16))
        sg=self.request.get('space_group')
        CopyableLabel(identity,text=self.request['formula'],font=(self.font_family,17,'bold')).pack(side='left',padx=(0,24))
        CopyableLabel(identity,text='空间群 '+(str(sg) if sg else '未知'),foreground=COLORS['muted']).pack(side='left')
        CopyableLabel(identity,text='请核对后生成',foreground=COLORS['accent'],font=(self.font_family,9)).pack(side='right')
        notebook=self.review_notebook=ttk.Notebook(self.body);notebook.pack(fill='both',expand=True)
        report=self.request['reading_report']
        for title,value in [('读取检查',reading_summary(report)),('有效文本',report['effective_text']),('建模条件',request_summary(self.request))]:
            frame=ttk.Frame(notebook);notebook.add(frame,text=title)
            summary=tk.Text(frame,height=7,wrap='word',exportselection=False,spacing3=4);bar=ttk.Scrollbar(frame,command=summary.yview)
            summary.configure(yscrollcommand=bar.set);bar.pack(side='right',fill='y');summary.pack(fill='both',expand=True)
            summary.insert('1.0',value);summary.configure(state='disabled')
        if self.request.get('llm_conversion'):
            frame=ttk.Frame(notebook);notebook.add(frame,text='生成器文本（实验）')
            text=tk.Text(frame,wrap='word',exportselection=False)
            bar=ttk.Scrollbar(frame,command=text.yview);text.configure(yscrollcommand=bar.set)
            bar.pack(side='right',fill='y');text.pack(fill='both',expand=True)
            text.insert('1.0',self.request['llm_conversion'].get('generator_text',''));text.configure(state='disabled')
        settings_page=ttk.Frame(notebook,padding=(2,14,2,0));notebook.add(settings_page,text='生成设置')
        settings=scroll_frame(settings_page)
        CopyableLabel(settings,text='参考结构',font=(self.font_family,13,'bold')).pack(fill='x',pady=(2,10))
        reference_row=ttk.Frame(settings);reference_row.pack(fill='x')
        self.reference_cif_var=tk.StringVar(value=self.request.get('reference_cif') or getattr(self,'reference_cif',''))
        ttk.Entry(reference_row,textvariable=self.reference_cif_var).pack(side='left',fill='x',expand=True,padx=(0,8))
        ttk.Button(reference_row,text='选择 CIF…',command=self.pick_reference_cif).pack(side='left')
        ttk.Button(reference_row,text='清除',command=lambda:(self.reference_cif_var.set(''),self.request.__setitem__('reference_cif',None))).pack(side='left',padx=(6,0))
        CopyableLabel(settings,text='保留参考晶格与坐标；文字用于核验，冲突写入报告。',foreground=COLORS['muted'],wraplength=1000).pack(fill='x',pady=(8,20))
        ttk.Separator(settings).pack(fill='x',pady=(0,20))
        CopyableLabel(settings,text='搜索与实验后端',font=(self.font_family,13,'bold')).pack(fill='x',pady=(0,8))
        self.search_var=tk.BooleanVar(value=previous.get('search_var',True));self.mattergen_var=tk.BooleanVar(value=previous.get('mattergen_var',False))
        self.chemeleon_var=tk.BooleanVar(value=previous.get('chemeleon_var',False));self.lapidary_rounds_var=tk.StringVar(value=previous.get('lapidary_rounds_var','0'))
        self.lapidary_full_var=tk.BooleanVar(value=previous.get('lapidary_full_var',False))
        self.chemeleon_model_var=tk.StringVar(value=previous.get('chemeleon_model_var',str(cfg.CHEMELEON_MODEL or '')))
        self.chemeleon_clip_var=tk.StringVar(value=previous.get('chemeleon_clip_var',str(cfg.CHEMELEON_CLIP_MODEL or '')))
        ttk.Checkbutton(settings,text='没有合格参考时，使用有限 PyXtal 搜索',variable=self.search_var).pack(anchor='w',pady=3)
        mattergen_available=cfg.MATTERGEN_PYTHON.is_file()
        ttk.Checkbutton(settings,text='使用 MatterGen' if mattergen_available else 'MatterGen · 未安装',
                        variable=self.mattergen_var,state='normal' if mattergen_available else 'disabled').pack(anchor='w')
        chemeleon_row=ttk.Frame(settings);chemeleon_row.pack(fill='x',pady=(5,0))
        ttk.Checkbutton(chemeleon_row,text='使用 Chemeleon 实验后端',variable=self.chemeleon_var).pack(side='left')
        ttk.Button(chemeleon_row,text='模型文件…',command=self.choose_chemeleon_models).pack(side='left',padx=(10,0))
        CopyableLabel(chemeleon_row,text='追加反馈轮数:').pack(side='left',padx=(16,4))
        ttk.Spinbox(chemeleon_row,from_=0,to=19,width=4,textvariable=self.lapidary_rounds_var).pack(side='left')
        ttk.Checkbutton(settings,text='启用完整实验链路',variable=self.lapidary_full_var).pack(anchor='w',pady=(10,0))
        CopyableLabel(settings,text='Robocrys → LLM 反馈 → CLIP / SMACT → 部分加噪续生成',foreground=COLORS['muted'],font=(self.font_family,9),wraplength=1000).pack(fill='x',pady=(0,8))
        CopyableLabel(settings,text='需另行安装 Chemeleon 并配置本地模型。所有候选仍需核验化学式、空间群与配位。',foreground=COLORS['muted'],wraplength=1000).pack(fill='x',pady=(6,15))
        CopyableLabel(settings,text=f'每 {cfg.GENERATION_TIMEOUT_SECONDS} 秒提示继续或终止。',foreground=COLORS['muted'],wraplength=1000).pack(fill='x')
        output=ttk.Frame(self.body);output.pack(side='bottom',fill='x',pady=(12,0),before=notebook)
        CopyableLabel(output,text='输出目录',foreground=COLORS['muted'],font=(self.font_family,9)).pack(side='left',padx=(0,12))
        self.output_var=tk.StringVar(value=previous.get('output_var',str(cfg.OUTPUT_DIR)))
        self.output_entry=ttk.Entry(output,textvariable=self.output_var);self.output_entry.pack(side='left',fill='x',expand=True)
        ttk.Button(output,text='更改…',command=self.pick_output).pack(side='left',padx=(8,0))
        ttk.Button(self.navigation,text='导出读取报告…',command=self.save_reading,style='Quiet.TButton').pack(side='left',padx=(0,12))
        self.buttons(self.start_generation,next_label='生成 CIF',back=self.review_back)

    def choose_chemeleon_models(self):
        dialog=tk.Toplevel(self.root);dialog.title('Chemeleon 本地模型文件');dialog.transient(self.root)
        dialog.geometry('760x205');dialog.resizable(True,False)
        body=ttk.Frame(dialog,padding=16);body.pack(fill='both',expand=True)
        for title,var in [('Chemeleon checkpoint',self.chemeleon_model_var),
                          ('Crystal CLIP checkpoint',self.chemeleon_clip_var)]:
            row=ttk.Frame(body);row.pack(fill='x',pady=5)
            CopyableLabel(row,text=title,width=24).pack(side='left')
            ttk.Entry(row,textvariable=var).pack(side='left',fill='x',expand=True,padx=6)
            def browse(target=var):
                path=filedialog.askopenfilename(title='选择 checkpoint',parent=dialog,
                    filetypes=[('模型权重','*.ckpt'),('所有文件','*')])
                if path:target.set(path)
            ttk.Button(row,text='选择…',command=browse).pack(side='left')
        CopyableLabel(body,text='两个文件均需存在；默认不会从网络下载权重。',wraplength=700).pack(anchor='w',pady=(8,0))
        ttk.Button(body,text='完成',command=dialog.destroy).pack(anchor='e',pady=(8,0))

    def save_reading(self):
        folder=filedialog.askdirectory(title='选择读取检查保存目录',parent=self.root)
        if not folder:return
        try:
            save_reading_files(self.request,folder)
            (Path(folder)/'input.json').write_text(json.dumps(self.request,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            messagebox.showinfo('已保存','读取报告、有效文本及完整 input.json 已保存到:\n'+folder,parent=self.root)
        except Exception as exc:messagebox.showerror('保存失败',str(exc),parent=self.root)

    def pick_output(self):
        p=filedialog.askdirectory(title='选择输出目录',parent=self.root)
        if p:self.output_var.set(p)

    def start_generation(self):
        self.request['reference_cif']=self.reference_cif_var.get().strip() or None
        import uuid
        folder=Path(self.output_var.get()).expanduser()/f"{self.request['formula']}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        try:folder.mkdir(parents=True,exist_ok=False)
        except Exception as exc:messagebox.showerror('无法创建输出目录',str(exc),parent=self.root);return
        request=deepcopy(self.request);search=self.search_var.get();mattergen=self.mattergen_var.get()
        try:
            feedback_rounds=int(self.lapidary_rounds_var.get())
            if not 0<=feedback_rounds<=19:raise ValueError('反馈轮数应为 0–19。')
            if self.lapidary_full_var.get() and (not self.chemeleon_var.get() or feedback_rounds):
                raise ValueError('完整实验链路需勾选 Chemeleon，追加反馈轮数设为0。')
            self.job=GenerationJob(request,folder,search=search,use_mattergen=mattergen,
                lapidary_full=self.lapidary_full_var.get(),use_chemeleon=self.chemeleon_var.get(),lapidary_feedback_rounds=feedback_rounds,
                lapidary_llm_config=self.llm_config,
                chemeleon_model=self.chemeleon_model_var.get().strip() or None,
                chemeleon_clip_model=self.chemeleon_clip_var.get().strip() or None)
        except Exception as exc:
            messagebox.showerror('无法启动建模进程',str(exc),parent=self.root);return
        self.page('正在建模','窗口可保持响应。结果将保存到:\n'+str(folder))
        self.progress_var=tk.StringVar(value='准备读取模型与数据库…');CopyableLabel(self.body,textvariable=self.progress_var,wraplength=830).pack(fill='x',anchor='w',pady=30)
        self.progress_bar=ttk.Progressbar(self.body,mode='indeterminate');self.progress_bar.pack(fill='x');self.progress_bar.start(20)
        self.busy=True;self.last_result=None
        ttk.Button(self.navigation,text='终止建模',command=self.stop_generation).pack(side='right')
        job=self.job
        self.root.after(100,lambda:self.poll(job))

    def ask_timeout(self):
        seconds=self.job.timeout_seconds;choice=tk.BooleanVar(value=False)
        window=tk.Toplevel(self.root);window.title('建模超时');window.transient(self.root);window.resizable(False,False)
        body=ttk.Frame(window,padding=22);body.pack(fill='both',expand=True)
        CopyableLabel(body,text=f'本轮建模已超过 {seconds:g} 秒。\n累计运行 {self.job.elapsed:.0f} 秒。\n继续会再运行 {seconds:g} 秒，届时再次提示。',wraplength=500,justify='left').pack(fill='x',pady=(0,18))
        row=ttk.Frame(body);row.pack(fill='x')
        def finish(keep):choice.set(keep);window.destroy()
        ttk.Button(row,text='终止建模',command=lambda:finish(False)).pack(side='left',padx=(0,20))
        ttk.Button(row,text=f'继续 {seconds:g} 秒',command=lambda:finish(True)).pack(side='right')
        window.protocol('WM_DELETE_WINDOW',lambda:finish(False));window.grab_set()
        self.root.wait_window(window)
        return choice.get()

    def stop_generation(self,show_review=True,*,timeout=False):
        if not self.busy:return
        result=self.job.cancel('timeout_stop' if timeout else 'user_stop',timeout=timeout)
        self.busy=False;self.progress_bar.stop();self.last_result=result
        if show_review:
            messagebox.showinfo('建模已终止','建模进程已停止。输入、读取报告和中间文件保存在:\n'+result['output_dir'],parent=self.root)
            self.show_review()

    def handle_events(self):
        for kind,value in self.job.poll():
            if kind=='progress':self.progress_var.set(value)
            elif kind=='done':
                self.busy=False;self.last_result=value;self.progress_bar.stop();self.show_result(value);return True
            elif kind=='error':
                self.busy=False;self.progress_bar.stop();messagebox.showerror('建模未完成',value['error']+'\n输入及错误保存在 '+value['output_dir'],parent=self.root)
                self.show_review();return True
        return False

    def poll(self,job=None):
        job=job or self.job
        if job is not self.job or not self.busy:return
        if self.handle_events():return
        if self.job.timeout_due():
            keep=self.ask_timeout()
            if not self.busy or self.handle_events():return
            if keep:self.job.continue_after_timeout()
            else:self.stop_generation(timeout=True);return
        self.root.after(150,lambda:self.poll(job))

    def show_result(self,result):
        if result.get('selection',{}).get('kind')=='geometric_placeholder':
            title='未找到通过完整验收的结构 · 已保存初始几何'
        elif result.get('accepted_model_found') is False:
            title='已保留输入几何 · 存在未通过的条件'
        else:
            title='已生成并通过已支持约束检查' if result['status']=='success' else '已生成初步模型 · 部分条件尚未验证'
        self.last_result=result;self.result_request=deepcopy(self.request)
        self.page('建模结果','查看结构参数、完整 CIF 和逐项核验报告。')
        status=self.identity_panel=panel(self.body,padding=14);status.pack(fill='x',pady=(0,14))
        CopyableLabel(status,text=self.request['formula'],font=(self.font_family,17,'bold')).pack(side='left',padx=(0,22))
        CopyableLabel(status,text=f"空间群 {result['actual_space_group']}",foreground=COLORS['muted']).pack(side='left')
        self.result_status_label=CopyableLabel(status,text=title,font=(self.font_family,9),
            foreground=COLORS['accent'] if result['status']=='success' else COLORS['warning'],wraplength=520)
        self.result_status_label.pack(side='right',fill='x',expand=True,padx=(18,0))
        self.result_notebook=ttk.Notebook(self.body);self.result_notebook.pack(fill='both',expand=True)
        parameters_page=ttk.Frame(self.result_notebook,padding=8)
        self.structure_page=ttk.Frame(self.result_notebook,padding=6)
        report_page=ttk.Frame(self.result_notebook,padding=8)
        self.result_notebook.add(parameters_page,text='CIF 与参数')
        self.result_notebook.add(self.structure_page,text='晶体结构')
        self.result_notebook.add(report_page,text='核验报告')
        text=self.readonly_scrolled_text(report_page);text.configure(wrap='word')
        lines=['CIF: '+result['output'],'报告: '+str(Path(result['output']).parent/'report.json'),
               '候补说明: '+result.get('summary_file',''),
               '\n来源: '+str(result['selected_source']),
               '\n选择规则: '+result.get('selection',{}).get('reason',''),
               '\n采用的假设:',*result.get('assumptions',[]),'\n未满足的条件:']
        lines += [f"{q['constraint']}: 目标 {q.get('expected')}；实际 {q.get('actual')}" for q in result['unmet_constraints']]
        lines += result['output_validation'].get('unverified_terms',[])
        lines+=['\n待核验原句:']
        for sentence in result.get('pending_sentences',[]):
            lines+=['• '+sentence['text'],'  原因: '+'; '.join(sentence['reasons'])]
        lines+=['\n未知字段: '+', '.join(result.get('unknown_fields',[])), '\n其他候选与当前模型的差异:']
        for candidate in result.get('candidate_differences',[]):
            fields=', '.join(candidate['differences']) or '摘要相同，完整坐标不同'
            lines+=[f"候选 {candidate['rank']}: {candidate['source']}；{fields}"]
        if not result.get('candidate_differences'):lines+=['本次只有一个去重候选。']
        if not result['unmet_constraints'] and not result['output_validation'].get('unverified_terms'):lines+=['没有发现已解析约束的失败项。']
        lines+=['\n几何检查不证明实验相或热力学稳定性。']
        text.insert('1.0','\n'.join(lines));text.configure(state='disabled')
        self.parameter_notebook=ttk.Notebook(parameters_page);self.parameter_notebook.pack(fill='both',expand=True)
        values_page=ttk.Frame(self.parameter_notebook)
        self.full_cif_page=ttk.Frame(self.parameter_notebook)
        self.parameter_notebook.add(values_page,text='参数与原子位点')
        self.parameter_notebook.add(self.full_cif_page,text='完整 CIF 原文')
        self.parameter_text=self.readonly_scrolled_text(values_page)
        self.cif_text=self.readonly_scrolled_text(self.full_cif_page)
        mono=next((name for name in ('Cascadia Code','Consolas','DejaVu Sans Mono') if name in tkfont.families(self.root)),self.font_family)
        self.cif_text.configure(font=(mono,10))
        ttk.Button(self.full_cif_page,text='复制完整 CIF',command=self.copy_complete_cif).grid(row=2,column=0,sticky='w',pady=8)
        try:
            from structure_display import read_cif_text
            self.display_cif_text=read_cif_text(result['output'])
            self.cif_text.insert('1.0',self.display_cif_text)
        except Exception as exc:
            self.display_cif_text=''
            self.cif_text.insert('1.0','无法读取 CIF 原文: '+str(exc))
        self.cif_text.configure(state='disabled')
        try:
            from structure_display import load_structure,structure_parameters,format_parameters
            self.display_structure,declared=load_structure(result['output'])
            tolerance=result.get('display',{}).get('symmetry_tolerance',{})
            self.display_parameters=structure_parameters(self.display_structure,declared=declared,status=result['status'],
                symprec=tolerance.get('symprec_A',cfg.SYMPREC),angle_tolerance=tolerance.get('angle_tolerance_deg',cfg.ANGLE_TOLERANCE))
            self.parameter_text.insert('1.0',format_parameters(self.display_parameters))
            self.build_structure_view(result)
        except Exception as exc:
            self.parameter_text.insert('1.0','结构展示未完成，CIF 与建模报告仍已保存。\n'+str(exc))
            CopyableLabel(self.structure_page,text='结构展示未完成: '+str(exc),wraplength=780).pack(fill='x')
        self.parameter_text.configure(state='disabled')
        display_info=result.get('display',{})
        if display_info.get('errors'):
            text.configure(state='normal');text.insert('end','\n\n示意图导出提示:\n'+'\n'.join(display_info['errors']));text.configure(state='disabled')
        ttk.Button(self.navigation,text='打开输出文件夹',command=lambda:self.open_folder(Path(result['output']).parent)).pack(side='left')
        ttk.Button(self.navigation,text='新建模型  ＋',command=self.show_home,style='Primary.TButton').pack(side='right')
        self._apply_page_layout()

    def readonly_scrolled_text(self,parent):
        widget=tk.Text(parent,wrap='none',exportselection=False,width=1,height=6,spacing3=3)
        vertical=ttk.Scrollbar(parent,orient='vertical',command=widget.yview)
        horizontal=ttk.Scrollbar(parent,orient='horizontal',command=widget.xview)
        widget.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        parent.rowconfigure(0,weight=1);parent.columnconfigure(0,weight=1)
        widget.grid(row=0,column=0,sticky='nsew');vertical.grid(row=0,column=1,sticky='ns');horizontal.grid(row=1,column=0,sticky='ew')
        return widget

    def copy_complete_cif(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.display_cif_text)

    def build_structure_view(self,result):
        from structure_display import normalize_view_options
        self.view_settings=normalize_view_options(self.display_structure,**result.get('display',{}).get('view_options',{}))
        self.view_settings['show_polyhedra']=True
        controls=ttk.Frame(self.structure_page);controls.pack(fill='x')
        CopyableLabel(controls,text='晶胞',foreground=COLORS['muted']).pack(side='left')
        self.repeat_var=tk.StringVar(value='1 × 1 × 1')
        ttk.Combobox(controls,textvariable=self.repeat_var,values=['1 × 1 × 1','2 × 2 × 2','3 × 3 × 3'],
                     width=12,state='readonly').pack(side='left',padx=6)
        self.bonds_var=tk.BooleanVar(value=True);self.labels_var=tk.BooleanVar(value=False)
        self.polyhedra_var=tk.BooleanVar(value=self.view_settings['show_polyhedra'])
        ttk.Checkbutton(controls,text='键',variable=self.bonds_var,command=self.update_structure_view).pack(side='left',padx=4)
        ttk.Checkbutton(controls,text='标签',variable=self.labels_var,command=self.update_structure_view).pack(side='left',padx=4)
        ttk.Checkbutton(controls,text='多面体',variable=self.polyhedra_var,command=self.update_structure_view).pack(side='left',padx=4)
        ttk.Button(controls,text='更新',command=self.update_structure_view,style='Quiet.TButton').pack(side='left',padx=4)
        # Keep every structure action in one explicit grid row.  ``pack`` can
        # leave the last controls visually below the first ones when the
        # parent is resized by a native Tk theme; a fixed grid row makes the
        # relationship clear and keeps PNG/HTML beside the viewer controls.
        actions=ttk.Frame(self.structure_page);actions.pack(fill='x',pady=6)
        action_buttons=[
            ('交互查看 ↗',self.open_crystal_viewer),
            ('显示设置…',self.open_view_settings),
            ('保存 PNG…',self.save_structure_png),
            ('导出 HTML',self.open_structure_html),
        ]
        for column,(label,command) in enumerate(action_buttons):
            button=ttk.Button(actions,text=label,command=command)
            button.grid(row=0,column=column,sticky='w',padx=(0,8 if column < len(action_buttons)-1 else 0))
        actions.grid_rowconfigure(0,weight=0)
        self.view_info=CopyableLabel(self.structure_page,text='',wraplength=820,font=(self.font_family,10))
        self.view_info.pack(fill='x',pady=(0,2))
        self.figure_host=ttk.Frame(self.structure_page);self.figure_host.pack(fill='both',expand=True)
        self.structure_result=result
        self.result_notebook.bind('<<NotebookTabChanged>>',self.on_result_tab)

    def open_view_settings(self):
        from structure_display import element_color,POLYHEDRON_NOTE
        if getattr(self,'settings_window',None) is not None and self.settings_window.winfo_exists():
            self.settings_window.lift();return
        dialog=self.settings_window=tk.Toplevel(self.root)
        dialog.title('结构图显示设置');dialog.transient(self.root);dialog.geometry('670x640');dialog.minsize(600,560)
        frame=ttk.Frame(dialog,padding=14);frame.pack(fill='both',expand=True)
        notebook=ttk.Notebook(frame);notebook.pack(fill='both',expand=True)
        atom_page=ttk.Frame(notebook,padding=12);poly_page=ttk.Frame(notebook,padding=12)
        notebook.add(atom_page,text='原子与键线');notebook.add(poly_page,text='配位多面体')
        symbols=sorted(self.display_structure.composition.get_el_amt_dict())
        styles=self.view_settings['element_styles']
        values={'elements':{},'bond_width':tk.StringVar(value=f"{self.view_settings['bond_width']:g}"),
                'show_polyhedra':tk.BooleanVar(value=self.polyhedra_var.get()),
                'centers':{},'neighbors':{},'cutoff':tk.StringVar(value='' if self.view_settings['polyhedra_cutoff'] is None else f"{self.view_settings['polyhedra_cutoff']:g}"),
                'automatic':tk.BooleanVar(value=self.view_settings['polyhedra_cutoff'] is None),
                'opacity':tk.StringVar(value=f"{self.view_settings['polyhedra_opacity']:g}")}
        self.settings_vars=values
        CopyableLabel(atom_page,text='大小为原子标记的直径倍率（0.1–5）。颜色支持 #RRGGBB。',wraplength=600).grid(row=0,column=0,columnspan=4,sticky='w',pady=(0,10))
        for column,title in enumerate(('元素','大小倍率','颜色','')):
            CopyableLabel(atom_page,text=title).grid(row=1,column=column,sticky='w',padx=5)
        for row,symbol in enumerate(symbols,2):
            size=tk.StringVar(value=f"{styles.get(symbol,{}).get('size',1.):g}")
            color=tk.StringVar(value=styles.get(symbol,{}).get('color',element_color(symbol)))
            values['elements'][symbol]={'size':size,'color':color}
            CopyableLabel(atom_page,text=symbol).grid(row=row,column=0,sticky='w',padx=5,pady=3)
            ttk.Spinbox(atom_page,from_=.1,to=5,increment=.1,textvariable=size,width=10).grid(row=row,column=1,padx=5,pady=3)
            ttk.Entry(atom_page,textvariable=color,width=14).grid(row=row,column=2,padx=5,pady=3)
            def choose_color(symbol=symbol,color=color):
                try:
                    from matplotlib.colors import to_hex,to_rgb
                    initial=to_hex(to_rgb(color.get()))
                except (ValueError,TypeError):initial=element_color(symbol)
                chosen=colorchooser.askcolor(color=initial,title=symbol+' 颜色',parent=dialog)[1]
                if chosen:color.set(chosen)
            ttk.Button(atom_page,text='选择颜色…',command=choose_color).grid(row=row,column=3,padx=5,pady=3)
        row=len(symbols)+3
        CopyableLabel(atom_page,text='键线粗细（0.1–12）:').grid(row=row,column=0,columnspan=2,sticky='w',pady=10)
        ttk.Spinbox(atom_page,from_=.1,to=12,increment=.1,textvariable=values['bond_width'],width=14).grid(row=row,column=2,sticky='w')
        CopyableLabel(atom_page,text='只改变显示样式，CIF 的晶格、坐标和占据保持原值。',wraplength=600).grid(row=row+1,column=0,columnspan=4,sticky='w',pady=8)
        ttk.Checkbutton(poly_page,text='显示配位多面体',variable=values['show_polyhedra']).pack(anchor='w',pady=(0,10))
        for label,key,chosen in [('中心元素','centers',self.view_settings['polyhedra_centers']),
                                 ('配位元素','neighbors',self.view_settings['polyhedra_neighbors'])]:
            group=ttk.LabelFrame(poly_page,text=label,padding=8);group.pack(fill='x',pady=5)
            for index,symbol in enumerate(symbols):
                variable=tk.BooleanVar(value=symbol in chosen);values[key][symbol]=variable
                ttk.Checkbutton(group,text=symbol,variable=variable).grid(row=index//5,column=index%5,sticky='w',padx=10,pady=3)
        distance=ttk.Frame(poly_page);distance.pack(fill='x',pady=10)
        entry=ttk.Entry(distance,textvariable=values['cutoff'],width=9)
        def cutoff_state():entry.configure(state='disabled' if values['automatic'].get() else 'normal')
        ttk.Checkbutton(distance,text='自动估计首个配位壳层',variable=values['automatic'],command=cutoff_state).pack(anchor='w')
        line=ttk.Frame(poly_page);line.pack(fill='x')
        CopyableLabel(distance,text='手动距离截断 (Å，0.4–8):').pack(side='left',pady=5)
        entry.pack(side='left',padx=8);cutoff_state()
        CopyableLabel(line,text='多面体不透明度（0–1）:').pack(side='left')
        ttk.Spinbox(line,from_=0,to=1,increment=.05,textvariable=values['opacity'],width=9).pack(side='left',padx=8)
        CopyableLabel(poly_page,text=POLYHEDRON_NOTE+'\n少于四个近邻或近邻共面时不绘制三维多面体。自动筛选结果可通过元素选择和截断调整。',
                      wraplength=570,justify='left').pack(fill='x',pady=14)
        buttons=ttk.Frame(frame);buttons.pack(fill='x',pady=(12,0))
        def reset_settings():
            from structure_display import normalize_view_options
            defaults=normalize_view_options(self.display_structure)
            for symbol,item in values['elements'].items():item['size'].set('1');item['color'].set(element_color(symbol))
            values['bond_width'].set('1.55');values['show_polyhedra'].set(True)
            values['automatic'].set(True);values['cutoff'].set('');values['opacity'].set('0.25');cutoff_state()
            for key,field in [('centers','polyhedra_centers'),('neighbors','polyhedra_neighbors')]:
                for symbol,variable in values[key].items():variable.set(symbol in defaults[field])
        ttk.Button(buttons,text='恢复默认',command=reset_settings).pack(side='left')
        ttk.Button(buttons,text='关闭',command=dialog.destroy).pack(side='right')
        ttk.Button(buttons,text='应用',command=self.apply_view_settings).pack(side='right',padx=8)

    def apply_view_settings(self):
        from structure_display import normalize_view_options
        values=self.settings_vars
        try:
            options=normalize_view_options(self.display_structure,
                element_styles={symbol:{'size':item['size'].get(),'color':item['color'].get()} for symbol,item in values['elements'].items()},
                bond_width=values['bond_width'].get(),show_polyhedra=values['show_polyhedra'].get(),
                polyhedra_centers=[s for s,v in values['centers'].items() if v.get()],
                polyhedra_neighbors=[s for s,v in values['neighbors'].items() if v.get()],
                polyhedra_cutoff=None if values['automatic'].get() else values['cutoff'].get(),
                polyhedra_opacity=values['opacity'].get())
        except Exception as exc:
            messagebox.showerror('显示设置无效',str(exc),parent=self.settings_window);return False
        previous=self.view_settings;previous_poly=self.polyhedra_var.get()
        self.view_settings=options;self.polyhedra_var.set(options['show_polyhedra'])
        if not self.update_structure_view():
            self.view_settings=previous;self.polyhedra_var.set(previous_poly);return False
        return True

    def on_result_tab(self,event=None):
        if self.result_notebook.select()==str(self.structure_page) and getattr(self,'structure_figure',None) is None:
            self.update_structure_view()

    def structure_options(self):
        n=int(self.repeat_var.get().split(' × ')[0])
        return {'repeat':(n,n,n),'show_bonds':self.bonds_var.get(),'labels':self.labels_var.get(),
                'status':self.structure_result['status'],**self.view_settings,'show_polyhedra':self.polyhedra_var.get()}

    def update_structure_view(self):
        try:
            from structure_display import make_figure
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg,NavigationToolbar2Tk
            figure=make_figure(self.display_structure,show_notes=False,**self.structure_options())
            # The workspace already shows formula, status and lattice values.
            # Keep the embedded canvas focused on the unit cell and polyhedra.
            axes=figure.axes[0];axes.set_title('');axes.set_axis_off()
            handles,labels=axes.get_legend_handles_labels()
            if axes.get_legend() is not None:axes.get_legend().remove()
            figure.legend(handles,labels,loc='upper left',bbox_to_anchor=(.02,.98),fontsize=9,frameon=False)
            figure.subplots_adjust(left=0,right=1,bottom=0,top=1)
            # Build the new figure first, preserving the old view on bad input.
            if getattr(self,'structure_figure',None) is not None:
                old_axes=self.structure_figure.axes[0]
                figure.axes[0].view_init(elev=old_axes.elev,azim=old_axes.azim,roll=old_axes.roll)
            if getattr(self,'structure_figure',None) is not None:self.structure_figure.clear()
            for child in self.figure_host.winfo_children():child.destroy()
            self.structure_figure=figure
            self.structure_canvas=FigureCanvasTkAgg(figure,master=self.figure_host)
            toolbar=NavigationToolbar2Tk(self.structure_canvas,self.figure_host,pack_toolbar=False);toolbar.update()
            for widget in [toolbar,*toolbar.winfo_children()]:
                try:widget.configure(background=COLORS['background'])
                except tk.TclError:pass
            toolbar.pack(side='bottom',fill='x')
            self.structure_canvas.get_tk_widget().pack(fill='both',expand=True)
            self.structure_canvas.draw()
            scene=figure.cif_scene
            info=f"显示位点: {scene['display_num_sites']}；周期副本: {scene['boundary_copies']}；配位多面体: {len(scene['polyhedra'])}"
            if scene['warnings']:info+='\n'+' '.join(scene['warnings'])
            self.view_info.configure(text=info)
            return True
        except Exception as exc:
            messagebox.showerror('无法显示结构图',str(exc),parent=self.root);return False

    def save_structure_png(self):
        path=filedialog.asksaveasfilename(parent=self.root,title='保存当前结构示意图',defaultextension='.png',
            initialdir=Path(self.structure_result['output']).parent,initialfile='structure_view.png',filetypes=[('PNG 图片','*.png')])
        if not path:return
        try:
            from structure_display import save_png
            # Keep exported images consistent with the compact in-app preview.
            # The explanatory note is useful for standalone diagnostic figures,
            # but made the GUI export unnecessarily crowded.
            options=self.structure_options();options['show_notes']=False
            save_png(self.display_structure,path,**options)
        except Exception as exc:messagebox.showerror('保存图片失败',str(exc),parent=self.root)

    def open_structure_html(self):
        try:
            import webbrowser
            from structure_display import save_html
            path=Path(self.structure_result['output']).parent/'structure_view.html'
            options=self.structure_options();options.pop('status')
            save_html(self.display_structure,self.display_parameters,path,cif_text=self.display_cif_text,**options)
            if not webbrowser.open(path.resolve().as_uri()):
                messagebox.showinfo('交互图已保存','浏览器未自动打开，可手动打开:\n'+str(path),parent=self.root)
        except Exception as exc:messagebox.showerror('打开交互图失败',str(exc),parent=self.root)

    def open_crystal_viewer(self):
        if self.viewer_starting:return
        import queue
        import threading
        options=self.structure_options()
        structure=self.display_structure.copy()
        parameters=deepcopy(self.display_parameters)
        cif_text=self.display_cif_text
        results=queue.Queue()
        self.viewer_starting=True
        self.view_info.configure(text='正在启动 Crystal Toolkit，构建周期近邻与多面体…')
        def start():
            try:
                from crystal_viewer import launch_viewer
                handle=launch_viewer(structure,parameters=parameters,cif_text=cif_text,
                                     open_browser=False,**options)
                results.put((handle,None))
            except Exception as exc:results.put((None,str(exc)))
        threading.Thread(target=start,daemon=True,name='cif-viewer-start').start()
        def poll():
            try:handle,error=results.get_nowait()
            except queue.Empty:
                self.root.after(100,poll);return
            self.viewer_starting=False
            if error:
                messagebox.showerror('Crystal Toolkit 查看器未启动',error,parent=self.root);return
            self.viewer_handles.append(handle)
            import webbrowser
            opened=webbrowser.open(handle.url)
            if self.view_info.winfo_exists():
                self.view_info.configure(text='Crystal Toolkit 已启动：'+handle.url+'\n浏览器中可旋转、缩放、调色和调整多面体；退出程序会关闭本地服务。')
            if not opened:
                messagebox.showinfo('查看器已启动','浏览器未自动打开，可复制此地址：\n'+handle.url,parent=self.root)
        self.root.after(100,poll)

    def open_folder(self,path):
        from platform_runtime import open_folder
        try:open_folder(path)
        except OSError as exc:messagebox.showerror('无法打开输出文件夹',str(exc),parent=self.root)


def main(*,llm_enabled=False,llm_config=None):
    try:root=tk.Tk()
    except tk.TclError as exc:
        print('无法打开图形界面: '+str(exc)+'\n请在桌面终端运行；无显示环境可使用 python run_cif.py --description 文件 --output-dir 目录。');return 1
    try:ttk.Style(root).theme_use('clam')
    except tk.TclError:pass
    CifApp(root,llm_enabled=llm_enabled,llm_config=llm_config);root.mainloop();return 0


if __name__=='__main__':raise SystemExit(main())
