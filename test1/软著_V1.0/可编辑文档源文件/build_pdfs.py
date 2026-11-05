"""Reproduce the two V1.0 preparation PDFs without modifying the frozen program."""
from pathlib import Path
import json, hashlib, math, unicodedata
from collections import Counter
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor, Color
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
from PIL import Image
import manual_content

HERE=Path(__file__).resolve().parent
OUT=HERE.parent
EVIDENCE=OUT/'05_版本与构建证据'
SHOTS=EVIDENCE/'测试日志/screenshots'
FONT='/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf'
pdfmetrics.registerFont(TTFont('CN',FONT))
pdfmetrics.registerFont(TTFont('DV','/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))
W,H=A4
M=42
NAVY=HexColor('#172B47'); BLUE=HexColor('#2E6495'); INK=HexColor('#25334A'); GRAY=HexColor('#697587')
LIGHT=HexColor('#EEF3F8')
NAME='CIF晶体结构建模软件'
VERSION='V1.0'
LAYOUT=[]
USED_CHARS=set()

def font_for(ch,code=False):
    if ord(ch)<128:return 'Courier' if code else 'Helvetica'
    if ord(ch) in pdfmetrics.getFont('CN').face.charToGlyph:return 'CN'
    if ord(ch) in pdfmetrics.getFont('DV').face.charToGlyph:return 'DV'
    raise ValueError(f'Missing glyph U+{ord(ch):04X} {ch!r}')

def tw(t,size,code=False):
    return sum(pdfmetrics.stringWidth(ch,font_for(ch,code),size) for ch in t)

def write(c,x,y,t,size=10,color=INK,code=False):
    USED_CHARS.update(t)
    c.setFillColor(color)
    tx=c.beginText(x,y)
    old=None
    for ch in t:
        f=font_for(ch,code)
        if f!=old:tx.setFont(f,size);old=f
        tx.textOut(ch)
    c.drawText(tx)
    return x+tw(t,size,code)

def wrap(t,width,size,code=False):
    # Character wraps retain all source characters, including indentation.
    lines=[];s='';w=0
    for ch in t:
        cw=tw(ch,size,code)
        if w+cw>width and s:lines.append(s);s='';w=0
        s+=ch;w+=cw
    if s or not lines:lines.append(s)
    return lines

def chrome(c,kind,p,total,subtitle):
    c.setFillColor(NAVY);c.rect(0,H-42,W,42,stroke=0,fill=1)
    write(c,M,H-27,NAME+' '+VERSION,12,HexColor('#FFFFFF'))
    ksize=8.5
    write(c,W-M-tw(kind,ksize),H-27,kind,ksize,HexColor('#DCE9F5'))
    c.setStrokeColor(HexColor('#CFD8E3'));c.line(M,37,W-M,37)
    write(c,M,23,subtitle,7.3,GRAY)
    n=f'第 {p:02d} / {total} 页'
    write(c,W-M-tw(n,8),23,n,8,GRAY)

def doc_meta(c,title):
    c.setTitle(NAME+' '+VERSION+' - '+title)
    c.setAuthor('申请准备项目；真实权利人待确认')
    c.setSubject('离线申请准备材料；提交前由申请人复核')


def build_manual():
    content=manual_content.PAGES
    titles=[content[0]['title'],'目录与阅读路线（一）','目录与阅读路线（二）','目录与阅读路线（三）']+[p['title'] for p in content[1:]]
    assert len(titles)==60
    pages=[content[0]]
    guides=[
      ['首次使用可先阅读安装和 NaCl 示例页面。','已有结构说明时选择文本粘贴或 TXT 导入。','需要逐项填写时选择关键词向导。','每个页面均说明输入、操作、输出和核对。','截图来自本次 V1.0 实际窗口。','截图环境为 Linux 图形会话；安装另用 Wine 验证。','说明书版本须与程序和申请表保持一致。','未知信息不应填写成未经证实的确定数值。','输入要求清单用于减少遗漏，不能保证唯一建模。','遇到失败先保留输入与报告，再定位阶段。'],
      ['中段页面说明读取检查、向导和生成控制。','原文证据可帮助发现条件漏读和误读。','多个化学式会警告并采用先识别的化学式。','空间群符号及编号应一致。','局部配位需要明确中心和邻居。','连接约束需要区分多面体和周期关系。','长度尺度的单位需随数值明确记录。','1800秒为 GUI 一次期限，可以继续续期。','候选来源与最终验收结论需分开查看。','仅有组成占位文件不能算验收通过。'],
      ['后段页面说明结果展示和 Python 接口。','静态图由 Matplotlib 生成。','离线 HTML 由 Plotly 生成。','Crystal Toolkit 在本地网页中交互查看。','绘图样式不改变真实结构坐标。','事实审计区分表达、回读、候选和目标匹配。','重建模式包含坐标，不能视为盲测。','外部模型推理需额外环境、权重和服务。','本次118项选定回归不代表材料命中率。','提交前核对权属、原生Windows验收和官方要求。']]
    for section in range(3):
        nav=[(f'{j+1:02d}',titles[j]) for j in range(section*20,(section+1)*20)]
        pages.append({'title':titles[section+1],'toc':nav,'guides':guides[section]})
    pages+=content[1:]
    assert len(pages)==60
    path=OUT/'03_软件使用说明书.pdf'
    c=canvas.Canvas(str(path),pagesize=A4,pageCompression=1)
    doc_meta(c,'软件使用说明书')
    stats=[]
    for no,p in enumerate(pages,1):
        chrome(c,'软件使用说明书',no,60,'申请准备版  /  冻结日期 2026-11-04')
        write(c,M,H-74,f'{no:02d}  '+p['title'],16.5,NAVY)
        c.bookmarkPage(f'manual_{no}')
        c.addOutlineEntry(p['title'],f'manual_{no}',0,False)
        bodytop=H-103
        min_y=H
        bodylines=0
        if 'toc' in p:
            y=bodytop
            write(c,M,y,'页码导航',10.6,BLUE);bodylines+=1;y-=21
            for dest,title in p['toc']:
                write(c,M+7,y,title,10.2)
                write(c,W-M-20,y,dest,10.2,BLUE)
                c.linkAbsolute('',f'manual_{int(dest)}',Rect=(M,y-4,W-M,y+12),thickness=0)
                y-=19;bodylines+=1
            y-=12
            write(c,M,y,'阅读提示',10.6,BLUE);bodylines+=1;y-=20
            for s in p['guides']:
                for part in wrap(s,W-2*M-13,10.2):
                    write(c,M+7,y,part,10.2);y-=15;bodylines+=1
            min_y=y
            stats.append({'page':no,'title':p['title'],'body_nonempty_display_lines':bodylines,'body_font_size':10.2,'minimum_y':round(min_y,2),'screenshot':None})
        else:
            shot=p.get('screenshot')
            opts=[]
            for fs in (10.5,10.2,10.0,9.7,9.4):
                lead=fs*1.30
                groups=[];height=0;nl=0
                for title,items in p['groups']:
                    textlines=[wrap('- '+s,W-2*M-12,fs) for s in items]
                    count=sum(len(a) for a in textlines)
                    height+=17+count*lead+8
                    nl+=1+count
                    groups.append((title,textlines))
                available=bodytop-53
                if height+(140 if shot else 0)<=available:
                    opts=(fs,lead,groups,height,nl);break
            if not opts:raise ValueError(('manual content exceeds page',no,p['title']))
            fs,lead,groups,height,bodylines=opts
            y=bodytop
            for title,items in groups:
                c.setFillColor(LIGHT);c.roundRect(M-4,y-4,W-2*M+8,17,3,stroke=0,fill=1)
                write(c,M+3,y+1,title,10.1,BLUE);y-=17
                for parts in items:
                    for part in parts:
                        write(c,M+7,y,part,fs);y-=lead
                y-=8
            min_y=y
            shotbox=None
            if shot:
                ip=SHOTS/shot
                with Image.open(ip) as im:iw,ih=im.size
                maxh=min(235,y-67)
                scale=min((W-2*M)/(iw),maxh/ih)
                dw,dh=iw*scale,ih*scale
                xx=(W-dw)/2;yy=y-dh-3
                assert yy>=58,(no,yy)
                c.drawImage(ImageReader(str(ip)),xx,yy,dw,dh,mask='auto')
                c.setStrokeColor(HexColor('#CCD7E5'));c.rect(xx,yy,dw,dh,stroke=1,fill=0)
                cap='界面实拍：'+shot+'  /  V1.0'
                write(c,M,yy-12,cap,7.4,GRAY)
                min_y=yy-12;shotbox=[round(z,2) for z in [xx,yy,dw,dh]]
            stats.append({'page':no,'title':p['title'],'body_nonempty_display_lines':bodylines,'body_font_size':fs,'minimum_y':round(min_y,2),'screenshot':shot,'screenshot_box':shotbox})
        assert bodylines>=30,(no,bodylines)
        assert min_y>=42,(no,min_y)
        c.showPage()
    c.save()
    LAYOUT.append({'file':path.name,'pages':stats})
    md=['# CIF晶体结构建模软件 V1.0 - 使用说明书目录','','完整说明书为60页；这是本项目编排方案，不表示官方要求所有说明书必须60页。','']
    md+=['| 页码 | 内容 |','| --- | --- |']
    md += [f'| {i} | {t} |' for i,t in enumerate(titles,1)]
    (OUT/'03_说明书目录.md').write_text('\n'.join(md)+'\n',encoding='utf-8')
    (HERE/'说明书页面.json').write_text(json.dumps(pages,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return path


def build_source():
    records=json.loads((HERE/'源码行记录.json').read_text(encoding='utf-8'))
    assert len(records)==16170
    # Blank lines alone were omitted by prepare_project.py; actual code is intact.
    names=list(dict.fromkeys(v['file'] for v in records))
    ids={n:f'{i+1:02d}' for i,n in enumerate(names)}
    n=len(records)//50
    chunks=[records[i*len(records)//n:(i+1)*len(records)//n] for i in range(n)]
    selected=list(range(30))+list(range(n-30,n))
    assert len(set(selected))==60
    size=8.2;leading=10.25
    prefix_width=tw('00:00000 ',size,True)
    textwidth=W-2*M-prefix_width
    allmap=[]
    for i,chunk in enumerate(chunks):
        lines=[]
        for record in chunk:
            parts=wrap(record['text'],textwidth,size,True)
            assert ''.join(parts)==record['text']
            lines.append({'file_id':ids[record['file']],**record,'display_fragments':parts})
        allmap.append({'complete_source_page':i+1,'actual_nonempty_source_lines':len(chunk),'display_lines':sum(len(r['display_fragments']) for r in lines),'selected_pdf_page':selected.index(i)+1 if i in selected else None,'lines':lines})
    path=OUT/'02_源程序鉴别材料.pdf'
    c=canvas.Canvas(str(path),pagesize=A4,pageCompression=1)
    doc_meta(c,'源程序鉴别材料')
    stats=[]
    for pageno,i in enumerate(selected,1):
        page=allmap[i]
        chrome(c,'源程序鉴别材料',pageno,60,'候选自主源码  /  权利归属待申请人确认')
        stage='前30页' if pageno<=30 else '后30页'
        write(c,M,H-65,f'{stage}  /  完整源码编排第 {i+1} / {n} 页',10,NAVY)
        files=list(dict.fromkeys(r['file'] for r in page['lines']))
        label='；'.join(ids[f]+' = '+f for f in files)
        ll=wrap(label,W-2*M,7.5)
        assert len(ll)<=2,(i,label)
        yy=H-82
        for l in ll:write(c,M,yy,l,7.5,GRAY);yy-=11
        y=H-102
        first=y
        for r in page['lines']:
            for partno,frag in enumerate(r['display_fragments']):
                prefix=f"{r['file_id']}:{r['line']:05d} " if partno==0 else '       + '
                write(c,M,y,prefix,size,GRAY,True)
                write(c,M+prefix_width,y,frag,size,INK,True)
                y-=leading
        low=y+leading
        if low<47:raise ValueError(('source overflow',pageno,i,low))
        assert page['actual_nonempty_source_lines']>=50
        stats.append({'page':pageno,'complete_source_page':i+1,'actual_nonempty_source_lines':page['actual_nonempty_source_lines'],'body_nonempty_display_lines':page['display_lines'],'body_font_size':size,'minimum_y':round(low,2),'files':files})
        c.showPage()
    c.save()
    index={'software_name':NAME,'version':VERSION,'scope':'candidate application source; ownership confirmation pending','input_source_record_count':len(records),'full_source_pages':n,'selection':'front 30 and final 30 continuous complete pages','blank_lines_omitted':True,'source_content_changed':False,'code_font_size':size,'file_ids':{ids[f]:f for f in names},'pages':allmap}
    (HERE/'源码页码原行号映射.json').write_text(json.dumps(index,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
    md=f'''# 源程序鉴别材料编排说明\n\n软件：{NAME} {VERSION}。\n\n- 输入为冻结快照中63个程序文件的16,170条非空源代码行。仅省略空行，保留其他字符、缩进、注释和次序。\n- 完整源码按每页50或51条原始非空行编为{n}页，抽取前30页和后30页，形成60页PDF。\n- 长行仅视觉折行，续行以“+”标记；续行不计入每页50条原始源码行。正文8.2点，A4纵向。\n- PDF页脚为材料页码，页首另示完整编排页码。每行前缀为“文件ID:原行号”，不是程序内容。\n- 文件ID、完整页码、PDF页码、源文件、原行号与显示片段详见可编辑文档源文件/源码页码原行号映射.json。\n- 完整候选源码快照与清单在05_版本与构建证据目录；前后页之间省略的中间页仍保存在快照中。\n- “候选自主源码”不是逐行原创认定。提交前由真实权利人审核复用、AI辅助和职务/合作关系，不包含第三方运行时、结构数据库、密钥或权重。\n'''
    (OUT/'02_源码编排说明.md').write_text(md,encoding='utf-8')
    LAYOUT.append({'file':path.name,'pages':stats})
    return path

if __name__=='__main__':
    outputs=[build_source(),build_manual()]
    (HERE/'PDF排版记录.json').write_text(json.dumps({'outputs':LAYOUT,'fonts':{'CN':FONT,'ASCII_code':'Courier','ASCII_body':'Helvetica','symbols':'DejaVuSans'},'all_characters_have_glyphs':True},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    for p in outputs:print(p.name,p.stat().st_size,hashlib.sha256(p.read_bytes()).hexdigest())
