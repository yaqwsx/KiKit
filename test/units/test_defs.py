from kikit.defs import Layer


def test_layerCollectionsContainLayers():
    for layers in [Layer.allCu(), Layer.innerCu(6), Layer.all(), Layer.allTech()]:
        assert all(isinstance(x, Layer) for x in layers)

    assert len(Layer.allCu()) == 32
    assert Layer.innerCu(2) == []
    assert Layer.innerCu(4) == [Layer.In1_Cu, Layer.In2_Cu]
