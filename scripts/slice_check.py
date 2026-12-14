"""Offline Bambu Studio plate verification. Local CLI only, no printer or upload operations."""
from __future__ import annotations
import argparse, hashlib, json, os, re, subprocess, tempfile, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf8')


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def expand(folder, name, chain=()):
    """Resolve a BBL preset including referenced machine templates before calling --load-settings."""
    if not name or Path(name).name != name or name in chain:
        raise ValueError(f"Invalid or circular preset {name}")
    data = read(folder / (name+'.json'))
    parent = data.pop("inherits", "")
    included = data.pop("include", [])
    result = expand(folder, parent, chain+(name,)) if parent else {}
    for spec in included:
        result.update(expand(folder, spec, chain+(name,)))
    result.update(data)
    return result


def compile_profiles(studio, work, template, *, bbl=None, filament=None, threshold=None, density=None):
    bbl = Path(bbl) if bbl else studio.parent.parent/'Resources/profiles/BBL'
    custom = read(template)
    printer, = custom["compatible_printers"]
    if printer not in ("Bambu Lab A1 0.4 nozzle","Bambu Lab A1 0.2 nozzle"):
        raise ValueError("This adapter requires an A1 0.4 or A1 0.2 preset")
    small = "0.2 nozzle" in printer
    filament = filament or ("Generic PLA @BBL A1" + (" 0.2 nozzle" if small else ""))
    machine = expand(bbl/'machine',printer)
    material = expand(bbl/'filament',filament)
    process = expand(bbl/'process',custom['inherits'])
    if printer not in material['compatible_printers'] or printer not in process['compatible_printers']:
        raise ValueError("Incompatible material or process")
    for k,v in custom.items():
        if k != 'inherits':
            process[k] = [v] if isinstance(process.get(k),list) and not isinstance(v,list) else v
    if threshold is not None:
        process["support_threshold_angle"]=str(threshold)
    if density is not None:
        if not .1 <= float(density) <= 5: raise ValueError("invalid filament density")
        material["filament_density"]=[str(density)]
    material['slow_down_layer_time']=['10' if small else '8']
    machine['z_hop']=['0.3' if small else '0.4']
    machine['default_filament_profile']=[filament]
    machine['default_print_profile']=process['name']
    for kind, data in [('machine',machine),('process',process),('filament',material)]:
        data['version']=read(bbl.parent/'BBL.json')['version']
        save(work/(kind+'.json'),data)
    return machine,process,material


def launch(studio, plate, work, template, **options):
    profiles=compile_profiles(studio,work,template,**options)
    cmd=[str(studio),'--datadir',str(work/'data'),'--debug','2','--arrange','0',
         '--load-settings',f'{work}/machine.json;{work}/process.json',
         '--load-filaments',str(work/'filament.json'),'--curr-bed-type','Textured PEI Plate',
         '--slice','0','--outputdir',str(work),'--export-3mf','check.3mf',
         '--export-settings',str(work/'effective.json'), str(plate)]
    env=dict(os.environ,HOME=str(work),XDG_CACHE_HOME=str(work/'cache'))
    with (work/'slicer.log').open('wb') as log:
        res=subprocess.run(cmd,cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
    if res.returncode or not (work/'check.3mf').exists():
        raise ValueError(f'Bambu Studio exit {res.returncode}: '+(work/'slicer.log').read_text(errors="replace")[-1200:])
    return profiles


def scalar(v):
    return v[0] if isinstance(v,list) and len(v)==1 else v


def check_profile(work,template):
    settings=read(work/'effective.json')
    custom=read(template)
    process=read(work/'process.json')
    check={k:process[k] for k in custom if k not in
           'type name from setting_id instantiation inherits version is_custom_defined compatible_printers'.split()}
    machine,material=read(work/'machine.json'),read(work/'filament.json')
    check.update(printer_settings_id=machine['name'],curr_bed_type='Textured PEI Plate',
                 nozzle_diameter=machine['nozzle_diameter'],filament_settings_id=material['name'],
                 filament_density=material['filament_density'],slow_down_layer_time=material['slow_down_layer_time'],
                 z_hop=machine['z_hop'],use_relative_e_distances='1',filament_diameter=material.get('filament_diameter','1.75'))
    def matches(a,b):
        try: return abs(float(a)-float(b))<1e-6
        except (ValueError,TypeError): return a==b
    diff={k:[v,settings.get(k)] for k,v in check.items() if not matches(scalar(v),scalar(settings.get(k)))}
    if diff or not settings.get("machine_start_gcode"):
        raise ValueError(f'profile mismatch or incomplete machine profile: {diff}')
    return {k:scalar(settings[k]) for k in check}


def toolpaths(data,settings,target):
    """Read relative extrusion by feature. Render XY endpoints (arcs shown as chords) of layer one."""
    import math
    from PIL import Image,ImageDraw
    img=Image.new('RGB',(1536,1536),'#f6f5ef')
    draw=ImageDraw.Draw(img)
    for i in range(0,1536,120):
        draw.line((i,0,i,1535),fill='#e2e2da')
        draw.line((0,1535-i,1535,1535-i),fill='#e2e2da')
    pattern=re.compile(rb' ([XYE])(-?[0-9.]+)')
    layers=0
    label=None
    kind=b''
    lengths={}
    first={}
    objects=set()
    x=y=None
    for line in data.splitlines():
        if line.startswith(b'; CHANGE_LAYER'):
            layers+=1
            continue
        if not layers: continue
        if line.startswith(b'; FEATURE: '):
            kind=line[11:].strip()
        elif line.startswith(b'; OBJECT_ID: '):
            label=line[13:].strip().decode()
        elif line.startswith(b'M82'):
            raise ValueError("Absolute extrusion mode not supported")
        elif line.startswith((b'G1 ',b'G2 ',b'G3 ',b'G0 ')):
            if b' X' not in line and b' Y' not in line: continue
            if layers!=1 and b' E' not in line: continue
            if layers==1:
                args=dict(pattern.findall(line))
                prev=(x,y)
                x=float(args.get(b'X',x or 0))
                y=float(args.get(b'Y',y or 0))
            idx=line.find(b' E')
            if idx<0 or kind in (b'',b'Custom'): continue
            e=float(line[idx+2:].split()[0])
            if e<=0: continue
            lengths[kind]=lengths.get(kind,0)+e
            support=kind.startswith(b'Support')
            brim=kind in (b'Brim',b'Skirt')
            if label and not support and not brim: objects.add(label)
            if layers==1 and None not in prev:
                if label and not support and not brim: first[label]=first.get(label,0)+e
                draw.line((prev[0]*6,1535-prev[1]*6,x*6,1535-y*6),
                          fill='#df8737' if support else '#839fae' if brim else '#154059',width=2)
    if not layers or not first or not objects:
        raise ValueError('No labeled first-layer model extrusion')
    img.save(target)
    mass=float(settings['filament_density'])*math.pi*(float(settings['filament_diameter'])/2)**2/1000
    return dict(layer_events=layers,model_object_count=len(objects),first_layer_model_count=len(first),
                support_g_est=round(sum(l for k,l in lengths.items() if k.startswith(b'Support'))*mass,3),
                brim_g_est=round(lengths.get(b'Brim',0)*mass,3),
                first_layer_extrusion_mm_by_id={k:round(v,4) for k,v in first.items()})


def inspect(plate,work,template,target):
    result=read(work/'result.json')
    if result["return_code"]!=0 or len(result["sliced_plates"])!=1: raise ValueError('Slicer failed or ambiguous plate')
    row=result['sliced_plates'][0]
    grams=sum(f['total_used_g'] for f in row['filaments'])
    duration=row['total_predication']
    settings=check_profile(work,template)
    with zipfile.ZipFile(plate) as src:
        expected=len(ET.fromstring(src.read('3D/3dmodel.model')).findall('.//{*}build/{*}item'))
    with zipfile.ZipFile(work/'check.3mf') as archive:
        if archive.testzip(): raise ValueError('Archive CRC error')
        data=archive.read('Metadata/plate_1.gcode')
        if hashlib.md5(data).hexdigest()!=archive.read('Metadata/plate_1.gcode.md5').decode().strip().lower():
            raise ValueError('Toolpath checksum mismatch')
        info=ET.fromstring(archive.read('Metadata/slice_info.config'))
        meta={m.get('key'):m.get('value') for m in info.findall('./plate/metadata')}
        version=info.find(".//header_item[@key='X-BBL-Client-Version']").get('value')
        warnings=[w.attrib for w in info.findall('.//warning')]
        bounds=json.loads(archive.read('Metadata/plate_1.json'))
        if (meta.get('outside')!='false' or duration<=0 or grams<=0 or abs(float(meta["prediction"])-duration)>2
                or abs(float(meta['weight'])-grams)>.03 or len(bounds['bbox_objects'])!=expected):
            raise ValueError(f'Plate metadata or object count mismatch: expected {expected}, {meta}')
        paths=toolpaths(data,settings,target/'first_layer.png')
        if paths['model_object_count']!=expected: raise ValueError(f"Missing model extrusion: {paths}")
    flags=[]
    if paths['first_layer_model_count']!=expected: flags.append('first_layer_contact')
    if row.get('warning_message'): flags.append(row['warning_message'])
    for w in warnings:
        if "not_support_traditional_timelapse" not in w.values(): flags.append(str(w))
    evidence=dict(status='sliced',production_ready=False,manual_review='pending',flags=flags,
                  source=plate.name,source_sha256=digest(plate),preset_sha256=digest(template),
                  slicer='Bambu Studio '+version,settings=settings,archive_sha256=digest(work/'check.3mf'),
                  toolpath_sha256=hashlib.sha256(data).hexdigest(),outside=False,objects=bounds['bbox_objects'],
                  warnings=warnings,seconds=round(duration),grams=round(grams,3),**paths,
                  feature_seconds={k:round(v,2) for k,v in row['feature_type_times'].items()})
    save(target/'slice.json',evidence)
    return evidence


def verify(plate,template,dest,studio=None,*,existing=None,**opts):
    plate,template,dest=map(lambda p:Path(p).resolve(),(plate,template,dest))
    if dest.exists(): raise FileExistsError(dest)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix='.slice-') as stage, tempfile.TemporaryDirectory() as temp:
        target=Path(stage)
        work=Path(temp).resolve()
        if existing:
            work=Path(existing)
        else:
            launch(Path(studio).resolve(),plate,work,template,**opts)
        evidence=inspect(plate,work,template,target)
        target.rename(dest)
    return evidence


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--studio',type=Path,required=True)
    cli.add_argument('--bbl',type=Path,help="BBL profiles folder (defaults to macOS app bundle)")
    cli.add_argument('--template',type=Path,required=True)
    cli.add_argument('--threshold',type=int,choices=range(0,91),metavar="0-90")
    cli.add_argument('--filament',help="Name of compatible BBL filament preset")
    cli.add_argument('--density',type=float,help="Declared filament density in g/cm³")
    cli.add_argument('--out-dir',type=Path,required=True)
    cli.add_argument('plate',type=Path,nargs='+')
    a=cli.parse_args()
    if len({p.stem for p in a.plate})!=len(a.plate): cli.error('Plate names must be unique within a batch')
    for p in a.plate:
        r=verify(p,a.template,a.out_dir/p.stem,a.studio,bbl=a.bbl,threshold=a.threshold,filament=a.filament,
                 density=a.density)
        print(f"{p}: {r['seconds']} s, {r['grams']} g, {r['flags']}",flush=True)


if __name__=='__main__': main()
