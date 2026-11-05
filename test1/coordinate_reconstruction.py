"""Finite, cell-aware reconstruction from grounded input coordinate records.

No material database is read here. spglib's *space-group operation database*
contains mathematical symmetry operations, not reference crystal structures.
Input metrics and printed representatives are retained without refinement.
"""
from __future__ import annotations

from functools import lru_cache
import itertools

import numpy as np
import spglib
from pymatgen.core import Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer


@lru_cache(maxsize=230)
def hall_settings(number):
    return tuple(h for h in range(1,531) if spglib.get_spacegroup_type(h).number==number)


def input_symprec(request):
    coords=request.get('explicit_coordinates',{})
    metric=request.get('lattice') or {}
    rounding=coords.get('printed_coordinate_precision',1e-8)
    # A user tolerance does not give an unlimited symmetry equivalence radius.
    stated=request.get('cell',{}).get('symprec',.01)
    return min(.1,max(.01,float(stated),rounding*max(metric.get(k,1.) for k in ['a','b','c'])*3.))


def _near(lattice, x, y, tolerance):
    return lattice.get_distance_and_image(x,y)[0] < tolerance


def _operations(lattice, number, tolerance):
    """Conjugate each compatible Hall setting into the actual input basis.

    For a centered primitive cell, a single dummy atom identifies the Bravais
    lattice basis transformation. It never supplies a material coordinate.
    Signed axis permutations cover nonstandard conventional settings. An
    operation is used only if its rotations preserve the supplied metric and
    the primitive translation lattice.
    """
    transforms=[('input basis',np.eye(3))]
    dataset=spglib.get_symmetry_dataset((lattice.matrix,[[0.,0.,0.]],[1]),symprec=tolerance)
    if dataset is not None:
        transforms.append(('Bravais conventional basis',np.asarray(dataset.transformation_matrix)))
    signed=[]
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product([-1,1],repeat=3):
            matrix=np.eye(3)[list(perm)]*np.asarray(signs)[:,None]
            signed.append(matrix)
    # The explicitly supplied basis is the first hypothesis. Other equivalent
    # settings remain available when a description uses nonstandard axes.
    signed.sort(key=lambda axes: not np.array_equal(axes,np.eye(3)))
    metric=lattice.matrix@lattice.matrix.T
    seen=set()
    for basis,transform in transforms:
        for axes in signed:
            p=axes@transform;pinv=np.linalg.inv(p)
            for hall in hall_settings(number):
                raw=spglib.get_symmetry_from_database(hall)
                rotations=np.einsum('ab,nbc,cd->nad',pinv,raw['rotations'],p)
                if not np.allclose(rotations,np.round(rotations),atol=1e-6): continue
                distorted=np.einsum('nba,bc,ncd->nad',rotations,metric,rotations)
                error=np.max(np.abs(distorted-metric))/np.max(np.abs(metric))
                if error > max(.004,4*tolerance/min(lattice.abc)): continue
                translations=(raw['translations']@pinv.T)%1
                # Centering translations can coincide in a primitive basis.
                operations={tuple(np.round(np.r_[r.ravel(),t%1],7)) for r,t in zip(rotations,translations)}
                key=tuple(sorted(operations))
                if key in seen: continue
                seen.add(key)
                yield [(np.asarray(v[:9]).reshape(3,3),np.asarray(v[9:])) for v in key], {
                    'hall_number':hall,'hall_choice':spglib.get_spacegroup_type(hall).choice,
                    'basis_method':basis,'input_to_operation_basis':p.tolist(),
                    'metric_relative_error':float(error),'origin_shift':[0.,0.,0.],
                }


def _stated_periodic_points(request):
    """Base positions stated in text, independent of a reference structure."""
    points=[];seen=set()
    for row in request.get('periodic_neighbors',[]):
        points.append(row['neighbor'])
    for row in request.get('periodic_sharing',[]):
        points.extend([row['partner'],*row['vertices']])
    result=[]
    for point in points:
        key=(point['site'],*np.round(np.asarray(point['frac_coords'])%1,10))
        if key not in seen:
            seen.add(key);result.append(point)
    return result


def _periodic_points_present(lattice, points, coords, labels, tolerance):
    """Reject settings that cannot contain the explicit text atoms.

    This cheap check uses base positions only. Relative images, distances and
    shared-vertex incidence still require the later full candidate validation.
    """
    by_label={label:[] for label in labels}
    for label,xyz in zip(labels,coords):
        by_label[label].append(xyz)
    return all(any(_near(lattice,point['frac_coords'],xyz,tolerance)
                   for xyz in by_label.get(point['site'],[])) for point in points)


def reconstruct(request, max_candidates=8):
    data=request.get('explicit_coordinates',{})
    diagnostics={'source':'explicit text coordinates','usable_input':bool(data.get('usable')),
                 'material_database_used':False,'target_structure_read':False,
                 'attempts':0,'compatible_operation_sets':0,'rejections':[],
                 'periodic_point_rejections':0}
    if not data.get('usable'):
        diagnostics['rejections']=[q for q in request.get('cell_consistency',{}).get('checks',[]) if not q['match']]
        return [],diagnostics
    lattice=Lattice.from_parameters(**request['lattice']);sites=data['sites']
    tolerance=input_symprec(request)
    # Printed 3-decimal coordinates can generate nearly duplicated images.
    merge_tolerance=max(.003,min(.08,data.get('printed_coordinate_precision',1e-8)*max(lattice.abc)*3.))
    expected_atoms=data['cell'].get('atom_count')
    rows=[]
    if data['site_mode']=='full-cell':
        if expected_atoms is not None and len(sites)!=expected_atoms:
            diagnostics['rejections'].append('Full-cell list disagrees with the supplied atom count');return [],diagnostics
        species=[s['element'] if s.get('occupancy',1)==1 else {s['element']:s['occupancy']} for s in sites]
        coords=[s['frac_coords'] if 'frac_coords' in s else lattice.get_fractional_coords(s['cart_coords']) for s in sites]
        structure=Structure(lattice,species,coords,site_properties={'input_site_label':[s['label'] for s in sites]})
        rows.append({'structure':structure,'source':'explicit text full-cell coordinates',
                     'input_coordinate_model':True,'assumptions':[
                         '直接按原文输入晶胞和全部原子坐标重建；未做空间群展开或坐标弛豫。',
                         '坐标与晶格保留原文打印精度。'],
                     'reconstruction':{'method':'full-cell','symprec_A':tolerance,'source_cell':data['cell']}})
        return rows,diagnostics
    number=request.get('space_group')
    if not number:
        diagnostics['rejections'].append('Asymmetric representatives need a space group');return [],diagnostics
    stated_points=_stated_periodic_points(request)
    diagnostics['stated_periodic_base_positions']=len(stated_points)
    seen=set()
    for operations,basis in _operations(lattice,number,tolerance):
        diagnostics['compatible_operation_sets']+=1
        # Finite origin search. Each choice is explicit in the candidate report.
        for origin in [(0,0,0),(.25,.25,.25),(.5,.5,.5),(.125,.125,.125)]:
            diagnostics['attempts']+=1;species=[];coords=[];orbit_sizes=[];labels=[];bad=False
            for site in sites:
                x=np.asarray(site.get('frac_coords') or lattice.get_fractional_coords(site['cart_coords']))
                orbit=[];shift=np.asarray(origin)
                for rotation,translation in operations:
                    y=(rotation@(x+shift)+translation-shift)%1
                    if not any(_near(lattice,y,z,merge_tolerance) for z in orbit): orbit.append(y)
                orbit_sizes.append(len(orbit))
                if site.get('multiplicity') and len(orbit)!=site['multiplicity']:
                    bad=True;break
                for y in orbit:
                    if any(_near(lattice,y,z,merge_tolerance) for z in coords): bad=True;break
                    species.append(site['element'] if site.get('occupancy',1)==1 else {site['element']:site['occupancy']})
                    coords.append(y);labels.append(site['label'])
                if bad: break
            if bad or expected_atoms and len(coords)!=expected_atoms: continue
            if stated_points and not _periodic_points_present(
                    lattice,stated_points,coords,labels,merge_tolerance):
                diagnostics['periodic_point_rejections']+=1
                continue
            structure=Structure(lattice,species,coords,site_properties={'input_site_label':labels})
            from structure_database import formula_key
            if formula_key(structure.composition)!=formula_key(request['formula']): continue
            key=tuple(sorted((s.species_string,*np.round(s.frac_coords,5)) for s in structure))
            if key in seen: continue
            seen.add(key)
            actual=SpacegroupAnalyzer(structure,symprec=tolerance).get_space_group_number()
            row={'structure':structure,'source':'explicit text symmetry-expanded coordinates',
                 'input_coordinate_model':True,'assumptions':[
                     '按照空间群操作在输入晶胞基底内展开代表位点；用该胞多重度逐位点核对。',
                     '有限枚举晶轴设置与原点，不证明展开约定唯一；坐标保留原文精度。'],
                 'reconstruction':{'method':'symmetry expansion in input basis',**basis,
                    'origin_shift':list(origin),'orbit_sizes':orbit_sizes,'merge_tolerance_A':merge_tolerance,
                    'symprec_A':tolerance,'inferred_space_group':actual,'source_cell':data['cell']}}
            rows.append(row)
            if len(rows)>=max_candidates: break
        if len(rows)>=max_candidates: break
    rows.sort(key=lambda q:q['reconstruction']['inferred_space_group']!=number)
    diagnostics.update(candidates=len(rows),symprec_A=tolerance,merge_tolerance_A=merge_tolerance,
                       operation_source='spglib mathematical space-group database; no material structures')
    if not rows: diagnostics['rejections'].append('No tested basis/origin agrees with per-row multiplicities and composition')
    return rows,diagnostics
