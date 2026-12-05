from math import pi, tan, radians, log, sqrt
import numpy as np
from scipy.integrate import quad
E = 210000.
A = lambda D, d=0.: pi/4*(D*D-d*d)
d, P = 72., 4.
d3 = d-1.226869*P; d2 = d-.649519*P; As = A((d2+d3)/2)
# bolt (stud with two nuts), VDI 2230 elements
LK = 561+155+200+12+25            # grip: sleeve + plates + rear washer 12 + front washer 25
dS = (2*(0.5*d/A(d3) + 0.4*d/A(d)) + (LK-40)/A(76) + 40/A(66.3))/E
# clamped parts: sleeve, washers, plates with 30 deg cone from bearing diameters
def cone(dw, t, dh, phi=30., Dmax=1e9):
    f = lambda z: 1/(E*A(min(dw+2*z*tan(radians(phi)), Dmax), dh))
    return quad(f, 0, t)[0]
d_sleeve = 561/(E*A(132, 82))
d_rw = 12/(E*A(132, 82))
d_fw = cone(109, 25, 82, Dmax=170)
d_rear = 2*cone(132, 100, 82)
d_front = cone(132, 77.5, 82) + cone(132, 77.5, 82)
dP = d_sleeve+d_rw+d_fw+d_rear+d_front
dP_exec_like = (561+355)/(E*A(132, 82)) + 2*12/(E*A(109, 82))
PhiK = dP/(dS+dP)
print(f"As={As:.0f} dS={dS:.4e} dP={dP:.4e} PhiK={PhiK:.3f}; exec-like dP={dP_exec_like:.3e} Phi={dP_exec_like/(dS+dP_exec_like):.3f}")
FA = 1737369.46*1.15/4; FAw = FA*300/315; Frev = 192972.33*1.15/4
fz_um = 2*3+2*3+2*2+2*2   # thread, nut bearing, washer/plate, plate/sleeve (Rz 10-40)
FZ = fz_um/1000/(dS+dP)
print(f"FA/col={FA/1e3:.1f} kN, settling fZ={fz_um} um -> FZ={FZ/1e3:.1f} kN")
for n in (1.0, .7, .5, .3):
    Phi = n*PhiK
    for FM in (.9*520e3,):
        FKR = FM-FZ-(1-Phi)*FA
        amp = Phi*(FAw+Frev)/2/As
        print(f"n={n}: Phi_en={Phi:.3f} FKR(315bar)={FKR/1e3:6.1f} kN  sigma_a={amp:5.1f} MPa  "
              f"margin(ASV/1.5=26.68)={26.68/amp:4.2f}")
# residual at executor's Phi=0.18 and FZ=20 kN
print("exec check FKR", (.9*520e3-20e3-(1-.18)*FA)/1e3)
# n for which clamp lost (FKR=0) with FZ=20kN
for FZx in (FZ, 20e3):
    Phi0 = 1-(.9*520e3-FZx)/FA
    print(f"FKR=0 at Phi_en={Phi0:.3f} (FZ={FZx/1e3:.1f}) -> n={Phi0/PhiK:.2f}")
# bending of column from plate rotation (C-shape, both ends rotated)
I = pi/64*76**4; W3 = pi/32*d3**3
for th_f, th_r in ((5e-4, 2.2e-4), (3e-4, 1.5e-4)):
    M = 2*E*I/LK*(th_f+th_r)/2*1.5  # fixed-fixed beam, opposite end rotations, mean
    print(f"theta {th_f},{th_r}: M~{M/1e6:.2f} kNm, sigma_b root range {M/W3:.1f} MPa (proof), amp@300bar {M/W3/2*300/315:.1f} MPa")
# Base sway 2-DOF: seat-level x and rotation, CG 320 mm above seat
M = 2200.; m_base = 161.; Icg = M*(0.9**2+0.64**2)/12
for kx in (3.76e8, 8.96e8):
    kz = 210000*19104/296*1e3  # N/m per saddle
    kth = 2*kz*0.369**2
    e = 0.32
    Mm = np.array([[M+m_base/2, M*e], [M*e, Icg+M*e*e]]); K = np.diag([kx, kth])
    w2 = np.linalg.eigvals(np.linalg.solve(Mm, K))
    f = np.sqrt(np.sort(w2.real))/2/pi
    print(f"kx={kx/1e6:.0f} kN/mm: f1={f[0]:.1f} Hz (mass at seat: {sqrt(kx/(M+m_base/2))/2/pi:.1f} Hz)")
