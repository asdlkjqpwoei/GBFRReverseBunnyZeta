"""Maintain the original import names and keyword arguments for existing Python callers."""

from functools import wraps
from inspect import signature

def MakeAdapter(PreviousName, Function, Parameters):
    Current = signature(Function)
    Names = Parameters.split()
    Old = Current.replace(
        parameters=[
            Parameter.replace(name=Name)
            for Name, Parameter in zip(Names, Current.parameters.values(), strict=True)
        ]
    )

    @wraps(Function)
    def Forward(*Arguments, **Keywords):

        if not Keywords:
            return Function(*Arguments)

        Bound = Old.bind(*Arguments, **Keywords)
        Bound.apply_defaults()

        return Function(*Bound.args)

    Forward.__name__ = PreviousName
    Forward.__qualname__ = PreviousName
    Forward.__signature__ = Old

    return Forward

def RegisterLegacy(Namespace, Entries):

    for OldName, Entry in Entries.items():

        if isinstance(Entry, tuple):
            Function, Parameters = Entry
            Namespace[OldName] = MakeAdapter(OldName, Function, Parameters)
        else:
            Namespace[OldName] = Entry
