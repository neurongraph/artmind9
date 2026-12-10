# Shapley split of a count R = E * d (endpoints x density) between two arms.
def split(Ea, da, Eb, db):
    Ra, Rb = Ea*da, Eb*db
    e = ((Ea-Eb)*da + (Ea-Eb)*db)/2; d = ((da-db)*Ea + (da-db)*Eb)/2
    return round(Ra), round(Rb), round(e), round(d)
# bank name-name: obs name 4017 vs 2093; rels 6234 vs 422
print("bank name-name", split(4017, 6234/4017, 2093, 422/2093))
# bank occasion edges: occasions 181 vs 27 ; edges 400 (351+49) vs 29
print("bank occ", split(181, 400/181, 27, 29/27))
print("brain name-name", split(1141, 1144/1141, 951, 291/951))
print("brain name-occ", split(681, 1361/681, 245, 607/245))
