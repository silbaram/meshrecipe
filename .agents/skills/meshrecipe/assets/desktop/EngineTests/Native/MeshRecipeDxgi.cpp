#include <windows.h>
#include <dxgi1_4.h>
#include <wrl/client.h>
#include <cstdint>
#include <cwchar>
using Microsoft::WRL::ComPtr;

// An unmatched or ambiguous description must never charge another GPU.
extern "C" __declspec(dllexport) int64_t __cdecl mr_gpu_local_usage_for(const wchar_t* name) {
    if (!name || !*name) return -1;
    ComPtr<IDXGIFactory1> factory;
    if (FAILED(CreateDXGIFactory1(IID_PPV_ARGS(&factory)))) return -1;
    ComPtr<IDXGIAdapter3> selected;
    for (UINT i = 0; ; ++i) {
        ComPtr<IDXGIAdapter1> adapter;
        HRESULT hr = factory->EnumAdapters1(i, &adapter);
        if (hr == DXGI_ERROR_NOT_FOUND) break;
        if (FAILED(hr)) return -1;
        DXGI_ADAPTER_DESC1 desc{};
        if (FAILED(adapter->GetDesc1(&desc))) return -1;
        if ((desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) || _wcsicmp(name, desc.Description) != 0) continue;
        if (selected || FAILED(adapter.As(&selected))) return -1;
    }
    DXGI_QUERY_VIDEO_MEMORY_INFO info{};
    if (!selected || FAILED(selected->QueryVideoMemoryInfo(0,DXGI_MEMORY_SEGMENT_GROUP_LOCAL,&info))) return -1;
    return static_cast<int64_t>(info.CurrentUsage);
}
