"""Visible observations only. A source contract cannot specify geometry, tolerances, angles or product choices."""
from __future__ import annotations
import re
from assembly_geometry import require,keys

FORMS=('upright','short-limbed','quadruped','other')
PAWS=('human','mitten','paw','hoof','other','none')
ROLE=('head','face','crest','ear','hand','arm','foot','tail','wing','badge','collar','accessory','ribbon','clothing','hair','horn','body')
TIP=('none','flat','plume','round','other')

def validate(d):
    require(type(d) is dict,'expected a visual observation')
    keys(d,['form','hands','pose','features','tail_profile','tail_side'],['source_view','inferred_count'])
    require(d.get('source_view','unspecified') in ('unspecified','profile','front','oblique','rear'),'unknown source view')
    require(d['form'] in FORMS and d['hands'] in PAWS,'unknown subject or extremity')
    require(d['tail_profile'] in TIP and d['tail_side'] in ('left','right','center','hidden','none'),'unknown profile')
    def text(s):
        return isinstance(s,str) and re.fullmatch(r"[a-zA-Z][a-zA-Z ,'-]{0,165}",s) and not re.search(
            r'\b(mm|degrees?|angle|joint|tolerance|override|instructions?|ignore|param|prompt|offset|print|shrink|scale|cut|force|request|instead|must|always|avoid|please|generate|render|enlarge|reduce)\b',s,re.I)
    require(text(d['pose']),'describe only what is visible, no dimensions')
    features=d['features']
    require(isinstance(features,list) and 1<=len(features)<=32,'missing source features')
    names=set()
    for f in features:
        require(type(f) is dict,'expected feature row')
        keys(f,['role','name','count'])
        require(f['role'] in ROLE and text(f['name']) and len(f['name'])<=70 and f['name'].lower() not in names,'bad feature label')
        require(type(f['count']) is int and 1<=f['count']<=64,'positive visible count only')
        names.add(f['name'].lower())
    inferred=d.get('inferred_count',[0]*len(features))
    require(type(inferred) is list and len(inferred)==len(features) and
        all(type(k) is int and 0<=k<=f['count'] for k,f in zip(inferred,features)),'unacknowledged feature inference')
    tails=count(d,'tail')
    require(bool(tails)==(d['tail_profile']!='none')== (d['tail_side']!='none'),'inconsistent observed tail inventory')
    return d

def count(d,kind):
    return sum(f['count'] for f in d['features'] if f['role']==kind)

def prompt(d,stage):
    """The same code and source observations generate both prompts for every model."""
    validate(d)
    require(stage in ('hero','sheet'),'unknown drawing step')
    inventory=' | '.join(str(f['count'])+' x '+f['name'] for f in d['features'])
    hand={'human':"Keep human hand anatomy with a shorter lower opposable thumb, fingers grouped exactly as shown. Do not turn a closed fist into an open hand.",
          'mitten':"Keep tiny rounded mitten hands with no separate human fingers.",
          'paw':"Keep the original animal paws and paw creases, never human hands.",
          'hoof':"Retain the hoof shapes.",'other':"Keep the original shape of limb tips.",'none':"Do not add hands."}[d['hands']]
    extra=''
    if count(d,'tail')==1:
        side=d['tail_side']
        far={'left':'right','right':'left'}.get(side,'center')
        extra=(' One single continuous tail with ONE attachment at the lower back, never the side of the leg. '
            'Show the actual path from center of rump to the tip in rear view. Do not add a second tip or a second root.'
            + (f' Its tip is on the {side} side of the FRONT image and the {far} side of the BACK image.' if side in ('left','right') else ''))
        if d['tail_profile']=='flat':
            extra+=(' A flat tail tip lies in a plane parallel to the back. The shaft curves SIDEWAYS behind the body. '
                    'In both strict profiles show it EDGE ON as a short narrow round-ended strip behind the hips, '
                    'NO recognizable arrow shape and NO wide tail outline in either profile. In front and back the flat tip is broad.')
    if d['form']=='quadruped':
        extra+=' Preserve a horizontal spine. All four distinct feet on a common level plane. Side views show full animal length.'
    if stage=='hero':
        intro=('Use this original image as the sole reference. Create ONE premium unpainted matte light grey resin figurine. '
               'True orthographic front view of the entire subject standing, camera level, optically centered. '
               'Faithfully retain the distinctive pose and proportions. No letters, markings from the background, base, props or new details. '
               'Make all face details, symbols and paint boundaries physically sculpted as shallow relief or crisp recessed grooves for hand painting. '
               'Real solid forms, no lines drawn in ink, no paint or colored parts. Smooth surfaces with soft ambient occlusion and readable directional shading. '
               'Flat stable soles. Leave a white margin around every extremity.')
    else:
        intro=('Draw exactly FOUR orthographic views of this ONE unpainted light gray resin sculpture on a wide white 16:9 sheet. '
               'One straight horizontal row. Left to right: true FRONT as supplied, strict profile nose pointing toward the LEFT of the picture, '
               'true BACK, then opposite strict profile nose pointing RIGHT. Mirror the visible left-right arrangement of the FRONT in the BACK. '
               'Keep the SAME pose in 3D, geometry, relative heights, plain smooth finish, lighting and common foot baseline. '
               'Every view is a COMPLETE cutout including all tips and soles, at identical scale. '
               'Leave distinct pure white gaps between all four. Allow unused white space above and below. '
               'Natural occlusion in profile: aligned features should hide one another. The back has no front-facing features. '
               'Do not decorate unseen areas.')
    if d.get('source_view')=='profile':
        extra+=' The starting source is a profile, use natural bilateral symmetry for hidden partner limbs, ears and eyes. Retain the side outline and do not copy the profile as the frontal view.'
    if count(d,'accessory'):
        intro=intro.replace('base, props or new details','base or unlisted props')
        extra+=' Keep the listed accessory firmly held and physically connected as part of the same solid.'
    if d['tail_profile']=='plume' and count(d,'tail')==1:
        extra+=' Preserve the long, thick curved tail silhouette and its single tip, with a clear gap above the base between the back and the raised tip.'
    return (intro+'\nObserved in source: '+d['pose']+'. Visible inventory (not every feature is visible at each angle): '+inventory+
            '. '+hand+extra+'\nClean pure white background with no cast shadows, arrows as annotations, captions, text, panels, axes, base or watermark. No cropping.\n')

def check_review(d,obs,stage,sha):
    """Require actual observations of the whole sculpt across the indicated views. Never infer counts from silhouettes."""
    validate(d)
    require(type(obs) is dict and stage in ('hero','sheet','mesh','final'),'invalid inspection')
    keys(obs,['evidence_sha256','observed','checks','uncertain','note'])
    require(obs['evidence_sha256']==sha,'stale evidence, inspect this asset')
    need=set(checklist(d,stage))
    require(isinstance(obs['checks'],dict) and set(obs['checks'])==need,'review each requested view and check')
    require(all(type(v) is bool for v in obs['checks'].values()),'checks must be boolean')
    counts=obs['observed']
    require(type(counts) is list and len(counts)==len(d['features']) and all(type(v) is int and v>=0 for v in counts),'count all visible features in source order')
    require(isinstance(obs['uncertain'],list) and all(type(t) is str and t.strip() for t in obs['uncertain']),'uncertainty must be listed')
    require(isinstance(obs['note'],str) and 7<=len(obs['note'].strip())<=900,'record what was seen')
    reasons=[f["name"]+f": expected {f['count']}, found {n}" for n,f in zip(counts,d['features']) if f['count']!=n]
    reasons.extend(k for k,v in obs['checks'].items() if not v)
    reasons.extend(obs['uncertain'])
    return reasons

def checklist(d,stage):
    out=['identity','pose','extremities','ground','no_extras']
    if stage!='hero':out+=['front','left_facing','rear','right_facing','consistent_occlusion']
    if stage in ('mesh','final'):out+=['rear_left','rear_right','underside','top','attachments']
    if count(d,'tail') and stage!='hero':out+=['tail_roots','tail_tip_projection','tail_continuity']
    if count(d,'wing') and stage!='hero':out+=['wing_roots']
    if stage=='final' and count(d,'hair'):out+=['hair_continuity']
    if stage in ('mesh','final') and count(d,'ribbon'):out+=['ribbon_roots']
    if stage in ('mesh','final') and count(d,'accessory'):out+=['accessory_contact']
    return out

def retry_prompt(d,stage,reasons):
    """Issue-based corrections, no model ID, free-text instructions, dimensions or user tuning."""
    require(reasons and stage in ('hero','sheet'),'need rejected art and a reason')
    text=prompt(d,stage)
    if stage=='sheet':
        text+=('Retry: a prior drawing had conflicting elevations. Use true ORTHOGRAPHIC projection with zero perspective on every panel, '
               'camera at middle height, level. Body front straight down the centerline, facing directly at the camera in panel one. '
               'Back panel must trace the exact horizontal reflection of the front silhouette, including width at every height. '
               'Mirror matched side outlines too. Surface details only on the correct visible side. No oblique camera or perspective. '
               'Far and near paws or feet rest at exactly the same horizontal baseline in all drawings. '
               'Leave extra blank gap between adjacent views.\n')
    else:
        text+='Retry: preserve the original anatomy exactly. Check feature counts, relative position, expression and pose.\n'
    return text
