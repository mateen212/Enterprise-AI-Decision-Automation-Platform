from pathlib import Path
from uuid import UUID


class LocalKnowledgeStorage:
    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def _path(self, tenant_id: UUID, document_id: UUID) -> Path:
        path = (self.root / str(tenant_id) / f"{document_id.hex}.bin").resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Knowledge storage path escaped its configured root")
        return path

    def put(self, tenant_id: UUID, document_id: UUID, content: bytes) -> None:
        path = self._path(tenant_id, document_id)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(content)
        path.chmod(0o600)

    def delete(self, tenant_id: UUID, document_id: UUID) -> None:
        self._path(tenant_id, document_id).unlink(missing_ok=True)
