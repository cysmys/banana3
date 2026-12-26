"""Project a calibrated room with its rear wall as a unit square (see room.ts)."""
import math


def room_camera(room):
    a, b, c, d, left, right = room
    if (any(not 0 <= value <= 1 for point in room for value in point) or
            d[0]-left[0] < .01 or right[0]-c[0] < .01 or left[1]-d[1] < .01 or right[1]-c[1] < .01 or
            b[0]-a[0] < .08 or c[0]-d[0] < .08 or d[1]-a[1] < .08 or c[1]-b[1] < .08):
        raise ValueError("invalid room guides")
    m = (left[1]-d[1]) / (left[0]-d[0])
    n = (right[1]-c[1]) / (right[0]-c[0])
    vx = (c[1]-d[1]+m*d[0]-n*c[0]) / (m-n)
    vy = d[1]+m*(vx-d[0])
    dx, dy = (a[i]-b[i]+c[i]-d[i] for i in range(2))
    det = (b[0]-c[0])*(d[1]-c[1])-(d[0]-c[0])*(b[1]-c[1])
    if abs(det) < .005:
        raise ValueError("degenerate rear wall")
    g = (dx*(d[1]-c[1])-dy*(d[0]-c[0])) / det
    h = (dy*(b[0]-c[0])-dx*(b[1]-c[1])) / det
    minimum = min(1, 1+g, 1+h, 1+g+h)
    if minimum < .25:
        raise ValueError("invalid perspective")
    for i in range(4):
        p, q = room[i], room[(i+1) % 4]
        if (q[0]-p[0])*(vy-p[1])-(q[1]-p[1])*(vx-p[0]) < .002:
            raise ValueError("vanishing point outside wall")
    u = [(1+g)*b[i]-a[i] for i in range(2)]
    v = [(1+h)*d[i]-a[i] for i in range(2)]

    def project(x, y, z):
        depth = z * minimum * .45
        weight = 1 + g*x + h*y - depth
        if weight < .01:
            raise ValueError("box behind camera")
        return ((a[0]+u[0]*x+v[0]*y-depth*vx)/weight,
                (a[1]+u[1]*x+v[1]*y-depth*vy)/weight)

    return project


def room_vertices(box, width, height):
    project = room_camera(box.room)
    c, s = math.cos(math.radians(box.yaw)), math.sin(math.radians(box.yaw))
    half = (box.xmax-box.xmin)/2
    vertices = []
    for z in (box.depth/2, -box.depth/2):
        for x, y in ((-half, box.ymin), (half, box.ymin), (half, 1), (-half, 1)):
            px, py = project(box.xmin+half+x*c+z*s, y, box.distance+z*c-x*s)
            vertices.append((px*width, py*height))
    return vertices
