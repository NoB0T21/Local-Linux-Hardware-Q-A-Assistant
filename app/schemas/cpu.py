"""CPU information schema parsed from lscpu."""

from pydantic import BaseModel


class CPUInfo(BaseModel):
    """Structured CPU hardware details."""

    model_name: str | None = None
    architecture: str | None = None
    sockets: int | None = None
    cores_per_socket: int | None = None
    threads_per_core: int | None = None
    total_logical_cpus: int | None = None
    max_mhz: float | None = None
    min_mhz: float | None = None
    l1d_cache: str | None = None
    l1i_cache: str | None = None
    l2_cache: str | None = None
    l3_cache: str | None = None
