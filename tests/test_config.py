import wisprflow.config as config


def test_get_dtype():
    import torch

    assert config.get_dtype("cuda") is torch.float16
    assert config.get_dtype("xpu") is torch.float16
    assert config.get_dtype("cpu") is torch.float32
    assert config.get_dtype("mps") is torch.float32


def test_force_cpu(monkeypatch):
    monkeypatch.setenv("WISPRFLOW_FORCE_CPU", "1")
    assert config.get_device() == "cpu"


def test_resolve_data_dir_env(monkeypatch, tmp_path):
    target = tmp_path / "mydata"
    monkeypatch.setenv("WISPRFLOW_DATA_DIR", str(target))
    assert config._resolve_data_dir() == target
