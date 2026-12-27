// Standalone MSVC regression. The test supplies CPU storage in place of D3D.
// No graphics application, user session, display or driver is needed.
#include <windows.h>
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>

#ifdef NDEBUG
#error The slot regression requires assertions enabled
#endif

constexpr UINT kBytes = 1920 * 1080 * 4;

struct Event {
    HANDLE value = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    Event() { assert(value); }
    Event(const Event&) = delete;
    Event& operator=(const Event&) = delete;
    ~Event() { CloseHandle(value); }
    void set() { assert(SetEvent(value)); }
    bool wait(DWORD ms) { return WaitForSingleObject(value, ms) == WAIT_OBJECT_0; }
};

struct D3D12_RANGE { size_t begin, end; };
struct ID3D12Resource {
    std::vector<uint8_t> pixels = std::vector<uint8_t>(kBytes);
    Event mapped, resume;
    bool pause = false, reject = false;
    HRESULT Map(UINT, D3D12_RANGE*, void** result) {
        if (reject) return E_FAIL;
        *result = pixels.data();
        if (pause) {
            mapped.set();
            assert(resume.wait(5000));
        }
        return S_OK;
    }
    void Unmap(UINT, D3D12_RANGE*) {}
};
struct ID3D12Fence {
    uint64_t completed = 0;
    uint64_t GetCompletedValue() const { return completed; }
};
struct ID3D12CommandAllocator {};
struct ID3D12GraphicsCommandList {};
struct D3D12_PLACED_SUBRESOURCE_FOOTPRINT {};
struct d3d12_wgl_framebuffer {};
enum DXGI_FORMAT { DXGI_FORMAT_UNKNOWN };
template<class T> using ComPtr = std::unique_ptr<T>;

// Contains the actual slot fields, locking, fetch and take_layout from the patch.
#include "publisher.inc"

int main() {
    PortalLab lab;
    lab.pitch = 7680;
    lab.done = std::make_unique<ID3D12Fence>();
    for (auto& s : lab.slot) s.bytes = std::make_unique<ID3D12Resource>();
    reader = &lab;
    source_window = reinterpret_cast<HWND>(1);
    std::vector<uint8_t> output(kBytes);
    auto check = [&](uint8_t expected) {
        assert(std::all_of(output.begin(), output.end(),
            [expected](uint8_t v) { return v == expected; }));
    };
    publish(lab);
    auto& first = *lab.slot[0].bytes;
    first.pause = true;
    uint64_t issued = 0;
    std::thread consumer([&] {
        assert(take_layout(source_window, output.data(), kBytes, &issued, true) == 1);
    });
    assert(first.mapped.wait(2000));
    Event entered, other, reused;
    std::thread producer([&] {
        entered.set();
        publish(lab);
        other.set();
        publish(lab);
        reused.set();
    });
    assert(entered.wait(2000));
    const bool overlaps = other.wait(500);
    const bool overwrote = reused.wait(40);
    first.resume.set();
    consumer.join();
    producer.join();
    assert(!overwrote && issued == 1);
    check(1);
    first.pause = false;
    // A failed map must release both locks, and not consume the last image.
    first.reject = true;
    assert(take_layout(source_window, output.data(), kBytes, &issued, true) == -4);
    first.reject = false;
    assert(take_layout(source_window, output.data(), kBytes, &issued, true) == 3);
    check(3);
    assert(issued == 3);
    assert(take_layout(source_window, output.data(), kBytes, &issued, false) == 0);
    publish(lab);
    auto& fourth = lab.slot[1].bytes->pixels;
    fourth.front() = 0xa1;
    fourth.back() = 0xb2;
    publish(lab);
    // Frame 5 has been submitted, but only 4 is ready for readback.
    lab.done->completed = 4;
    assert(take_layout(nullptr, output.data(), kBytes, &issued, false) == -9);
    assert(take_layout(source_window, output.data(), kBytes, &issued, false) == 4);
    assert(issued == 5);
    assert(output[kBytes - lab.pitch] == 0xa1 && output[lab.pitch - 1] == 0xb2);
    output[kBytes - lab.pitch] = output[lab.pitch - 1] = 4;
    check(4);
    assert(take_layout(source_window, output.data(), kBytes, &issued, true) == 0);
    lab.done->completed = 5;
    assert(take_layout(source_window, output.data(), kBytes, &issued, true) == 5);
    check(5);
    std::printf("other slot progressed=%d; protected slot intact; final retry OK\n", overlaps);
    return overlaps ? 0 : 1;
}
