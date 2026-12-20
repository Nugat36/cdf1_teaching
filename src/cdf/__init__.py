"""

Intro to project ...


Setup
=====

In order to use this library, ...


Main concepts
=============

Describe typical classes found in project

.. autoclass:: SampleClassName
   :members:


"""

try:
    import Rhino
except ModuleNotFoundError as exc:
    if exc.name != "Rhino":
        raise
    _HAS_RHINO = False
else:
    _HAS_RHINO = True
    from .geometry_basics import *
    from .algorithms import *
    from . import material_processes_0
    from .material_processes_0 import *
    from .material_processes_1_mesh import *
    from .material_processes_1_brep import *
    from .material_processes_1_volume import *

# If you add a new python file...

__all__ = (
    ["simulate_water_ripples", "simulate_clay_snake", "material_processes_0"]
    if _HAS_RHINO
    else []
)
