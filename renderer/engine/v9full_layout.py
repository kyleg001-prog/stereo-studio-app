from context_v9 import *
def config(a,b):
    import v8_source as vs
    assert a in edges and b in edges and a<b
    vs.j8=temp
    vs.edges=edges
    vs.pieces=[]
    for l,r in zip(edges,edges[1:]):
        if l<a or l>=b:continue
        parts=math.ceil((r-l)/272)
        div=[l]+[l+10*round((r-l)*i/(parts*10)) for i in range(1,parts)]+[r]
        for f,g in zip(div,div[1:]):
            vs.pieces.append((f,g,max(l,f-20),min(r,g+20)))
    assert vs.pieces[0][0]==a and vs.pieces[-1][1]==b
    return vs
