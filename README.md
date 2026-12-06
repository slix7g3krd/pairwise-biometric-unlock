# pairwise-biometric-unlock

## 领域

应用开发

## 主题

指纹与人脸解锁

## 说明

成功按会话、失败按备用、变更按失效。

## 目录

- `mobile/__init__.py`
- `mobile/biometric.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_biometric.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
