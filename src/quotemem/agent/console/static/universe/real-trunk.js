/* Both growers draw one matrix through the bark, leaves, depth pass and shadow.
   Keep its identity when the trunk gives way, including across changes of detail. */
import * as THREE from "./three.js";

const axis = new THREE.Vector3(), pivot = new THREE.Matrix4(), slide = new THREE.Matrix4();

export function brokenTrunk(tree, site, shade) {
  const { instance, x, z } = tree;
  const y = instance.y;
  const standing = instance.m.clone();
  const radius = Math.min(0.24, tree.height * 0.024);
  const wood = new THREE.CylinderGeometry(radius * 0.8, radius, 0.32, 11);
  const point = wood.attributes.position;
  for (let i = 0; i < point.count; i++) {
    if (point.getY(i) > 0) {
      const tooth = Math.sin(39 * point.getX(i) + 29 * point.getZ(i));
      point.setY(i, point.getY(i) + 0.072 * tooth);
    }
  }
  wood.computeVertexNormals();
  const bark = new THREE.MeshStandardMaterial({ color: 0x594333 });
  const cut = new THREE.MeshStandardMaterial({ color: 0xd2a86a });
  const stump = new THREE.Mesh(wood, [bark, cut, bark]);
  stump.position.set(x, y + 0.16, z);
  stump.castShadow = stump.receiveShadow = true;
  site.add(stump);
  const shadow = shade && new THREE.Mesh(new THREE.PlaneGeometry(1, 1), shade);
  if (shadow) {
    shadow.rotation.order = "YXZ";
    shadow.rotation.x = -Math.PI / 2;
    site.add(shadow);
  }
  function refresh() {
    for (const level of instance.tp.meshes) { level.bark.stale = level.leaves.stale = true; }
  }
  return {
    bend(nx, nz, tilt) {
      instance.felled = true;
      // The wood flexes at the cut. The crown takes the weight before the trunk lies flat.
      const angle = tilt * 0.83 + 0.035 * Math.sin(tilt * 8) * Math.sin(tilt * 2);
      axis.set(nz, 0, -nx);
      const base = Math.sin(tilt) * 0.46;
      pivot.makeRotationAxis(axis, angle).multiply(slide.makeTranslation(-x, -y - 0.28, -z));
      pivot.premultiply(slide.makeTranslation(x + nx * base, y + 0.28, z + nz * base));
      instance.m.multiplyMatrices(pivot, standing);
      if (shadow) {
        const reach = tree.height * Math.sin(angle);
        shadow.position.set(x + nx * reach * 0.64, y + 0.025, z + nz * reach * 0.64);
        shadow.rotation.y = Math.atan2(nx, nz);
        shadow.scale.set(tree.height * 0.47, Math.max(0.1, reach), 1);
      }
      refresh();
    },
    restore() {
      instance.felled = false;
      instance.m.copy(standing);
      refresh();
      stump.removeFromParent();
      wood.dispose(); bark.dispose(); cut.dispose();
      shadow?.removeFromParent();
      shadow?.geometry.dispose();
    },
  };
}
