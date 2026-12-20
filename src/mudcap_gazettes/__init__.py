"""Natural-disaster recognition acts from the French and Belgian official gazettes.

Two pipelines build the same pair of tables, one row per act and one row per act
and municipality, keyed to the Eurostat LAU and NUTS geography:

- :mod:`mudcap_gazettes.fr` - CatNat decrees from the Journal officiel, joined
  to the GASPAR register;
- :mod:`mudcap_gazettes.be` - calamity acts from the Moniteur belge /
  Belgisch Staatsblad.
"""

__version__ = "1.0.0.dev0"
