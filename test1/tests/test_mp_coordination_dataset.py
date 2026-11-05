from mp_coordination_dataset import assign_family_partitions


def _rows():
    return [
        {'material_id': 'mp-a', 'crystal_system': 'Cubic',
         'composition_bucket': 'simple', 'structure_family': 'family-1'},
        {'material_id': 'mp-b', 'crystal_system': 'Cubic',
         'composition_bucket': 'simple', 'structure_family': 'family-1'},
        {'material_id': 'mp-c', 'crystal_system': 'Cubic',
         'composition_bucket': 'complex', 'structure_family': 'family-2'},
        {'material_id': 'mp-d', 'crystal_system': 'Orthorhombic',
         'composition_bucket': 'complex', 'structure_family': 'family-3'},
        {'material_id': 'mp-e', 'crystal_system': 'Orthorhombic',
         'composition_bucket': 'simple', 'structure_family': 'family-4'},
        {'material_id': 'mp-f', 'crystal_system': 'Orthorhombic',
         'composition_bucket': 'simple', 'structure_family': 'family-5'},
    ]


def test_structure_families_never_cross_partition():
    rows = assign_family_partitions(_rows())
    partitions = {}
    for row in rows:
        previous = partitions.setdefault(row['structure_family'], row['partition'])
        assert row['partition'] == previous


def test_family_partition_is_deterministic():
    result_a = assign_family_partitions(_rows())
    result_b = assign_family_partitions(_rows())
    assert [row['partition'] for row in result_a] == [row['partition'] for row in result_b]
