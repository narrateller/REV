"""Independent Mindlin plate FE (Q4, full 2x2) of A2-0 front plate 680x640, 4 supports at 460 pitch.
Units N, mm, MPa. Not the executor's 3D solid model."""
import numpy as np, scipy.sparse as sp, scipy.sparse.linalg as spl, sys

E, NU, F = 210000., 0.3, 1.737e6
W, H, PITCH = 680., 640., 460.
WX, WY = 79., 32.5


def grid(L, h, extra):
    pts = set(np.round(np.arange(-L/2, L/2+1e-9, h), 6)) | set(extra)
    return np.array(sorted(pts))


def run(t, r_sup_out, h=5., r_sup_in=41., load=(90., 132.5), k_spring=None):
    xs = grid(W, h, [-WX, WX, -230-41, -230+41, 230-41, 230+41])
    ys = grid(H, h, [-WY, WY, -230-41, -230+41, 230-41, 230+41])
    nx, ny = len(xs), len(ys)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    nid = np.arange(nx*ny).reshape(nx, ny)
    els = []
    for i in range(nx-1):
        for j in range(ny-1):
            cx, cy = (xs[i]+xs[i+1])/2, (ys[j]+ys[j+1])/2
            if abs(cx) < WX and abs(cy) < WY:
                continue
            if np.hypot(abs(cx)-230, abs(cy)-230) < 41:
                continue
            els.append((nid[i, j], nid[i+1, j], nid[i+1, j+1], nid[i, j+1]))
    els = np.array(els)
    D = E*t**3/(12*(1-NU**2))
    Db = D*np.array([[1, NU, 0], [NU, 1, 0], [0, 0, (1-NU)/2]])
    G = E/(2*(1+NU)); Ds = 5/6*G*t*np.eye(2)
    gp = np.array([-1, 1])/np.sqrt(3)
    rows, cols, vals = [], [], []
    fvec = np.zeros(3*nx*ny)
    xy = np.c_[X.ravel(), Y.ravel()]
    loadA = 0.; loadnodes = {}
    for e in els:
        c = xy[e]
        ke = np.zeros((12, 12))
        for xi in gp:
            for eta in gp:
                N = .25*np.array([(1-xi)*(1-eta), (1+xi)*(1-eta), (1+xi)*(1+eta), (1-xi)*(1+eta)])
                dN = .25*np.array([[-(1-eta), (1-eta), (1+eta), -(1+eta)], [-(1-xi), -(1+xi), (1+xi), (1-xi)]])
                J = dN @ c; dJ = np.linalg.det(J); dNx = np.linalg.solve(J, dN)
                # dof per node: w, bx (rot -> slope dw/dx), by
                Bb = np.zeros((3, 12)); Bs = np.zeros((2, 12))
                for a in range(4):
                    Bb[0, 3*a+1] = dNx[0, a]; Bb[1, 3*a+2] = dNx[1, a]
                    Bb[2, 3*a+1] = dNx[1, a]; Bb[2, 3*a+2] = dNx[0, a]
                    Bs[0, 3*a] = dNx[0, a]; Bs[0, 3*a+1] = -N[a]
                    Bs[1, 3*a] = dNx[1, a]; Bs[1, 3*a+2] = -N[a]
                ke += (Bb.T @ Db @ Bb + Bs.T @ Ds @ Bs)*dJ
        dof = np.ravel([[3*n, 3*n+1, 3*n+2] for n in e])
        rows.append(np.repeat(dof, 12)); cols.append(np.tile(dof, 12)); vals.append(ke.ravel())
        cen = c.mean(0); r = np.hypot(*cen)
        if load[0] <= r <= load[1]:
            d1, d2 = c[2]-c[0], c[3]-c[1]; A = abs(d1[0]*d2[1]-d1[1]*d2[0])/2
            loadA += A
            for n in e:
                loadnodes[n] = loadnodes.get(n, 0)+A/4
    K = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(3*nx*ny,)*2)
    p = F/loadA
    for n, a in loadnodes.items():
        fvec[3*n] += p*a
    used = np.unique(els)
    rr = np.hypot(np.abs(xy[:, 0])-230, np.abs(xy[:, 1])-230)
    sup_nodes = [n for n in used if r_sup_in-1e-6 <= rr[n] <= r_sup_out+1e-6]
    fixed = [] if k_spring else [3*n for n in sup_nodes]
    if k_spring:
        # tributary area per node from elements of the support ring
        trib = {}
        for e in els:
            c = xy[e]; cen = c.mean(0)
            if r_sup_in <= np.hypot(abs(cen[0])-230, abs(cen[1])-230) <= r_sup_out:
                d1, d2 = c[2]-c[0], c[3]-c[1]; A = abs(d1[0]*d2[1]-d1[1]*d2[0])/2
                for n in e: trib[n] = trib.get(n, 0)+A/4
        K = K + sp.csr_matrix((np.array([k_spring*a for a in trib.values()]), (3*np.array(list(trib)), 3*np.array(list(trib)))), shape=K.shape)
        sup_nodes = list(trib)
    free_mask = np.zeros(3*nx*ny, bool)
    for n in used:
        free_mask[3*n:3*n+3] = True
    free_mask[fixed] = False
    fr = np.where(free_mask)[0]
    u = np.zeros(3*nx*ny)
    u[fr] = spl.spsolve(K[fr][:, fr].tocsc(), fvec[fr])
    w = u[0::3]
    if k_spring:
        tw = np.array([trib[n] for n in sup_nodes]); w = w - (w[sup_nodes]*tw).sum()/tw.sum()
    def at(x, y):
        k = np.argmin(np.hypot(xy[:, 0]-x, xy[:, 1]-y)); return w[k]
    patch = max(w[n] for n in loadnodes)
    win_edge = at(0, WY)
    face_max = max(w[n] for n in used)
    th=np.hypot(u[1::3],u[2::3]); theta=float(np.mean(th[sup_nodes]))
    return dict(theta_sup=theta, t=t, r_sup=r_sup_out, h=h, loadA=loadA, w_window_edge=win_edge, w_patch_max=patch,
                w_max=face_max, win_side=at(WX, 0))


if __name__ == "__main__" and len(sys.argv) > 2:
    h = float(sys.argv[1])
    for t in (155., 160., 165.):
        for rs, tw in ((64., 12.), (83., 25.)):
            r = run(t, rs, h, k_spring=E/tw)
            print("springs", tw, {k: (round(float(v), 5) if not isinstance(v, str) else v) for k, v in r.items()}, flush=True)
elif __name__ == "__main__":
    h = float(sys.argv[1]) if len(sys.argv) > 1 else 5.
    for rs in (54.5, 66., 83.):
        for t in (155., 160., 165., 200.):
            r = run(t, rs, h)
            print({k: (round(v, 5) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
