from .settings import USE_DYNAMODB

if USE_DYNAMODB:
    from .storage_dynamo import DynamoStorage as _StorageImpl
else:
    from .storage_sql import SqlStorage as _StorageImpl

_storage = _StorageImpl()


def get_storage():
    return _storage
