"""Generate traceable isostructural substitutions from the local MP index."""
import json

from pymatgen.core import Lattice, Structure

from structure_database import retrieve
from candidate_policy import reference_metadata
from constraint_retrieval import ranked_reference_mappings


def substitute_candidates(constraints, root=None, max_references=256, max_candidates=24):
    rows = retrieve(constraints["formula"],constraints["space_group"],root=root,anonymous=True,limit=max_references)
    ranked, errors = ranked_reference_mappings(rows, constraints)
    # Try the best assignment of each reference first, so permutations of one
    # reference cannot exhaust the expensive coordinate-validation budget.
    first, remaining, seen = [], [], set()
    for item in ranked:
        mid = item[1]['material_id']
        (remaining if mid in seen else first).append(item)
        seen.add(mid)
    queue = first + remaining
    candidates=[]
    for key, row, mapping in queue:
        if len(candidates) >= max_candidates:
            break
        try:
            s=Structure.from_file(row["standard_cif"]);s.replace_species(mapping)
            metric=constraints.get("lattice")
            assumption="source lattice reused; equilibrium lattice of substituted composition not predicted"
            if metric:
                values=dict(zip(["a","b","c","alpha","beta","gamma"],s.lattice.parameters))
                values.update(metric if isinstance(metric,dict) else {"a":metric})
                sg=constraints["space_group"]
                if sg and sg>=195:
                    values.update(b=values["a"],c=values["a"],alpha=90.,beta=90.,gamma=90.)
                elif sg and 75<=sg<=194:
                    values.update(b=values["a"])
                s=Structure(Lattice.from_parameters(**values),s.species,s.frac_coords)
                assumption="requested lattice imposed; source fractional coordinates reused"
            candidates.append({"source":"local prototype substitution","structure":s,"reference_material_id":row["material_id"],
                               "prototype_id":row["prototype_id"],"element_mapping":mapping,"assumptions":[assumption],
                               "reference_evidence":{**reference_metadata(row),
                                                     'energy_applies_to_candidate':False},
                               "reference_cif":row["standard_cif"],
                               "retrieval_ranking":{"constraint_cost":key[0],"chemical_cost":key[1],
                                                    "cached_features_are_admission_evidence":False},
                               "provenance":json.loads(row["provenance_json"])})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({'material_id':row.get('material_id'),'error':str(exc)})
    return candidates,{"backend":"local prototype substitution","references":len(rows),
                       "ranked_mappings":len(ranked),"generated":len(candidates),
                       "truncated":len(candidates)<len(queue),
                       "retrieval_may_be_truncated":len(rows)>=max_references,
                       "ranking":"CN, neighbor inventory and sharing; then chemical similarity",
                       "cached_features_are_admission_evidence":False,"errors":errors}
