// Differential probe only. Run in separate processes against the reference and
// candidate Coin4 libraries. Compare the entire stdout, not just hit counts.
#include <Inventor/SoDB.h>
#include <Inventor/SoPickedPoint.h>
#include <Inventor/actions/SoRayPickAction.h>
#include <Inventor/details/SoFaceDetail.h>
#include <Inventor/details/SoPointDetail.h>
#include <Inventor/lists/SoPickedPointList.h>
#include <Inventor/nodes/SoCoordinate3.h>
#include <Inventor/nodes/SoIndexedFaceSet.h>
#include <Inventor/nodes/SoMaterial.h>
#include <Inventor/nodes/SoMaterialBinding.h>
#include <Inventor/nodes/SoNormal.h>
#include <Inventor/nodes/SoNormalBinding.h>
#include <Inventor/nodes/SoSeparator.h>

#include <iostream>
#include <memory>

namespace {
template<class Node>
Node* append(SoSeparator& scene) {
    auto* node = new Node;
    scene.addChild(node);  // Coin owns this child.
    return node;
}

bool record(const SoPickedPoint& hit) {
    const auto* detail = hit.getDetail();
    if (!detail || detail->getTypeId() != SoFaceDetail::getClassTypeId()) return false;
    const auto& face = *static_cast<const SoFaceDetail*>(detail);
    std::cout << " hit " << face.getFaceIndex() << ' ' << face.getPartIndex()
              << ' ' << hit.getMaterialIndex();
    for (int i = 0; i < 3; ++i) {
        std::cout << ' ' << hit.getPoint()[i] << ' ' << hit.getNormal()[i];
    }
    for (int i = 0; i < face.getNumPoints(); ++i) {
        const auto& p = *face.getPoint(i);
        std::cout << " v " << p.getCoordinateIndex() << ' ' << p.getMaterialIndex()
                  << ' ' << p.getNormalIndex() << ' ' << p.getTextureCoordIndex();
    }
    return true;
}

bool check() {
    auto unref = [](SoSeparator* root) { root->unref(); };
    std::unique_ptr<SoSeparator, decltype(unref)> root(new SoSeparator, unref);
    root->ref();
    auto* points = append<SoCoordinate3>(*root);
    auto* normals = append<SoNormal>(*root);
    auto* colors = append<SoMaterial>(*root);
    auto* materials = append<SoMaterialBinding>(*root);
    auto* binding = append<SoNormalBinding>(*root);
    auto* faces = append<SoIndexedFaceSet>(*root);
    // Misses before/after hits, an intervening quad, a degenerate triangle,
    // two depths at the same position and a shared edge.
    const SbVec3f vertices[] = {
        {0,0,0}, {2,0,0}, {0,2,0}, {2,2,0}, {4,0,0}, {4,2,0},
        {0,0,1}, {2,0,1}, {0,2,1}, {6,0,0}, {6,2,0}
    };
    points->point.setValues(0, 11, vertices);
    const int32_t indices[] = {0,1,2,-1, 1,3,2,-1, 1,4,5,3,-1, 0,0,0,-1,
                               6,7,8,-1, 4,9,5,-1, 9,10,5,-1};
    faces->coordIndex.setValues(0, 29, indices);
    for (int i = 0; i < 32; ++i) {
        normals->vector.set1Value(i, SbVec3f(i / 32.f, 0.f, 1.f));
        colors->diffuseColor.set1Value(i, SbColor(i / 32.f, 0.f, 0.f));
        faces->normalIndex.set1Value(i, 31 - i);
        faces->materialIndex.set1Value(i, (i * 3) % 32);
    }
    const int mb[] = {SoMaterialBinding::OVERALL, SoMaterialBinding::PER_FACE,
                      SoMaterialBinding::PER_FACE_INDEXED, SoMaterialBinding::PER_VERTEX,
                      SoMaterialBinding::PER_VERTEX_INDEXED};
    const int nb[] = {SoNormalBinding::OVERALL, SoNormalBinding::PER_FACE,
                      SoNormalBinding::PER_FACE_INDEXED, SoNormalBinding::PER_VERTEX,
                      SoNormalBinding::PER_VERTEX_INDEXED};
    std::cout << std::hexfloat;
    for (int m : mb) for (int n : nb) for (bool all : {false, true}) {
        binding->value = n;
        materials->value = m;
        bool missed = false, single = false, multi = false;
        for (int x = -1; x <= 25; ++x) for (int y = -1; y <= 9; ++y) {
            SoRayPickAction ray(SbViewportRegion(1920, 1080));
            ray.setRay(SbVec3f(x / 4.f, y / 4.f, 5.f), SbVec3f(0, 0, -1), 0, 10);
            ray.setPickAll(all);
            ray.apply(root.get());
            const int count = ray.getPickedPointList().getLength();
            missed |= count == 0;
            single |= count == 1;
            multi |= count > 1;
            std::cout << m << ' ' << n << ' ' << all << ' ' << x << ' ' << y << ' ' << count;
            for (int i = 0; i < count; ++i) {
                if (!record(*ray.getPickedPoint(i))) return false;
            }
            std::cout << '\n';
        }
        if (!missed || !single || multi != all) return false;
    }
    return std::cout.good();
}
}  // namespace

int main() {
    SoDB::init();
    const bool ok = check();
    SoDB::finish();
    return ok ? 0 : 1;
}
