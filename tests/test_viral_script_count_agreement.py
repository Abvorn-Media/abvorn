import pytest
from abvorn.domination.viral_script_generator import _counted_niche, ViralScriptGenerator

def test_counted_niche_agrees_for_one_and_many():
    assert _counted_niche(1, "tv") == "1 TV"
    assert _counted_niche(4, "tv") == "4 TVs"
    assert _counted_niche(1, "gaming-mouse") == "1 Gaming mouse"
    assert _counted_niche(2, "4k-monitors") == "2 4K monitors"

def test_generated_hook_uses_singular_for_one_product():
    g = ViralScriptGenerator()
    s = g.generate({"title":"Best TVs 2026","niche":"tv","url":"https://abvorn.com/reviews/tv/x.html"}, platforms=["instagram"], products=[{"name":"A"}])
    hook = s["instagram"]["hook"]
    assert "1 TV" in hook
    assert "1 TVs" not in hook
