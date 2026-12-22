#!/usr/bin/env python3
"""
Surgical patches applied to anonymix007/dxvk (branch: umd) for Adreno 740 WDDM D3D11 UMD:
  1. Add DXGI_FORMAT_P010 and DXGI_FORMAT_P016 to D3D11VideoProcessorView::IsYCbCrFormat()
     so 10-bit HDR HEVC Main10 / VP9 Profile 2 / AV1 10-bit hardware decode surfaces use
     DXVK's GPU YCbCr->RGB color matrix instead of being treated as raw RGB.
  2. External KMD-managed VkImage import in D3D11CommonTexture:
     - Honor A740_DXVK_IMPORT_LINEAR (0x40000000) -> VK_IMAGE_TILING_LINEAR
     - Honor A740_DXVK_IMPORT_OPENED (0x20000000) -> initialLayout = VK_IMAGE_LAYOUT_GENERAL
       so consumer processes (e.g. dwm.exe) never discard producer-written shared atlases
       via UNDEFINED -> GENERAL transitions
     - Keep imageInfo.shared = true and imageInfo.layout = VK_IMAGE_LAYOUT_GENERAL while
       setting sharing.mode = None (skipping duplicate ExportImageInfo / DxvkKeyedMutex)
     - Skip redundant CheckImageSupport throw for already-created external VkImages
  3. Preserve upstream DXVK dxvk.tilerMode = true (preferRenderPassOps / GpRenderPassSecondaryCmd)
     on Mesa Turnip (verified glitch-free on Mesa 27.0 Turnip across WinUI 3 / Direct2D / Settings /
     Start Menu / Quick Settings / Edge with substantial frame-rate gains on Adreno 740).
  4. Fix upstream dxbc-spirv eMinF10 handling in SignatureEntry::getScalarType() and
     ir_utils/ir_disasm: normalize eMinF10 (min2_8f, used by Windows Direct2D d2d1.dll
     ISG1/OSG1 signatures) to eF32 alongside eMinF16 so LowerMin16Pass never emits
     illegal 16-bit OpTypeFloat(16) Input/Output variables without StorageInputOutput16
     on GPUs with shaderFloat16=1 and storageInputOutput16=0 (such as Mesa Turnip).
"""
import sys
from pathlib import Path


def replace_once(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        print(f"  [already applied] {label}")
        return
    if old not in text:
        raise RuntimeError(f"Patch anchor not found for: {label} in {path}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"  [ok] {label}")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <dxvk-root>")
    root = Path(sys.argv[1])

    from hashlib import sha256
    def digest(s):
        return sha256(s.encode()).hexdigest()[:16]
    overlay = {
        'src/dxvk/dxvk_queue.cpp': ('0b20e2a2cb0a2e20', 'cdb52cba59323136', 'a2fa2b7792f3f204', [('    entry.submit = std::move(submitInfo);', '    entry.submit = std::move(submitInfo);\n\n    if (submissionId && m_parked && !m_borrowed && m_submitQueue.empty()\n     && !m_callback && !m_stopped.load() && m_lastError.load() == VK_SUCCESS\n     && m_device->a740Target.load(std::memory_order_relaxed) == submissionId) {\n      // Leave a counted FIFO reservation until processEntry pops it.\n      m_submitQueue.emplace();\n      m_submitQueue.back().timeline = submissionId;\n      m_borrowed = m_touched = true;\n      lock.unlock();\n      m_device->a740Inline.store(submissionId, std::memory_order_relaxed);\n      try {\n        processEntry(entry);\n      } catch (...) {\n        lock.lock();\n        markDeviceLostLocked();\n        if (!m_submitQueue.empty() && m_submitQueue.front().timeline == submissionId)\n          m_submitQueue.pop();\n        m_borrowed = false;\n        m_submitCond.notify_all();\n        m_appendCond.notify_one();\n        lock.unlock();\n        throw;\n      }\n      lock.lock();\n      m_borrowed = false;\n      if (!m_parked || !m_submitQueue.empty())\n        m_appendCond.notify_one();\n      lock.unlock();\n      return;\n    }'), ('        if (isUma && !trimmedIdle && m_submitQueue.empty() && !m_stopped.load()) {\n          if (!m_appendCond.wait_for(lock, std::chrono::seconds(5), [this] {\n            return m_stopped.load() || !m_submitQueue.empty();\n          })) {\n            lock.unlock();\n            auto& mm = m_device->m_objects.memoryManager();\n            if (mm.hasIdleCleanupPending())\n              mm.trim();\n            trimmedIdle = true;\n            continue;\n          }\n        } else {\n          m_appendCond.wait(lock, [this] {\n            return m_stopped.load() || !m_submitQueue.empty();\n          });\n        }\n\n        if (m_stopped.load())\n          return;\n\n', '        if (isUma && !trimmedIdle && m_submitQueue.empty() && !m_stopped.load()) {\n          m_touched = false;\n          m_parked = true;\n          auto wake = m_appendCond.wait_for(lock, std::chrono::seconds(5));\n          m_parked = false;\n          while (m_borrowed)\n            m_appendCond.wait(lock);\n          if (m_stopped.load())\n            return;\n          if (m_submitQueue.empty()) {\n            if (!m_touched && wake == std::cv_status::timeout) {\n              lock.unlock();\n              auto& mm = m_device->m_objects.memoryManager();\n              if (mm.hasIdleCleanupPending())\n                mm.trim();\n              trimmedIdle = true;\n            }\n            continue;\n          }\n        } else {\n          m_appendCond.wait(lock, [this] {\n            return m_stopped.load() || !m_submitQueue.empty();\n          });\n        }\n        if (m_stopped.load())\n          return;\n\n'), ('      // Submit command buffer to device.', '      processEntry(entry);\n    }\n  }\n\n  void DxvkSubmissionQueue::processEntry(DxvkSubmitEntry& entry) {\n      // Submit command buffer to device.'), ('      m_device->m_objects.memoryManager().performTimedTasks();\n    }', '      m_device->m_objects.memoryManager().performTimedTasks();'), ('          if (entry.timeline > publishedSubmission())\n            m_submitTimeline.store(entry.timeline, std::memory_order_release);\n          m_finishQueue.push(std::move(entry));\n', '          auto id = entry.timeline;\n          m_finishQueue.push(std::move(entry));\n          if (id > publishedSubmission())\n            m_submitTimeline.store(id, std::memory_order_release);\n')]),
        'src/dxvk/dxvk_queue.h': ('e87424ea6b2df4aa', 'db0fc23faf240410', '6a83c30e0f44ec38', [('    dxvk::thread                m_submitThread;', '    bool m_parked = false, m_borrowed = false, m_touched = false;\n    void processEntry(DxvkSubmitEntry& entry);\n\n    dxvk::thread                m_submitThread;'), ('    dxvk::thread                m_submitThread;\n    dxvk::thread                m_finishThread;\n', ''), ('    void submitCmdLists();', '    dxvk::thread                m_submitThread;\n    dxvk::thread                m_finishThread;\n\n    void submitCmdLists();')]),
        'src/dxvk/dxvk_cmdlist.h': ('c40682f746cb9891', 'c40682f746cb9891', '79ac7f18ecc6404b', [('    DxvkCommandList(DxvkDevice* device);', '    bool a740Write = false;\n    DxvkCommandList(DxvkDevice* device);'), ('      // Only images can be primaries', '      if (access == DxvkAccess::Write) {\n        if constexpr (std::is_same_v<T, DxvkImage>)\n          a740Write |= bool(object->info().shared);\n        if constexpr (std::is_same_v<T, DxvkBuffer>)\n          a740Write |= object->a740Imported;\n      }\n      // Only images can be primaries')]),
        'src/dxvk/dxvk_cmdlist.cpp': ('29a2155c47607d23', '29a2155c47607d23', '008f66777ed15b6d', [('  void DxvkCommandList::init() {', '  void DxvkCommandList::init() {\n    a740Write = false;')]),
        'src/dxvk/dxvk_buffer.h': ('1813004ecc03aafa', '1813004ecc03aafa', '528708ba5435b2d7', [('    const DxvkBufferCreateInfo& info() const {', '    bool a740Imported = false;\n    const DxvkBufferCreateInfo& info() const {')]),
        'src/dxvk/dxvk_buffer.cpp': ('7485f2d11d3447d9', 'a95a5d5642f07bc6', '679887be90c8fa2d', [('    auto storage = allocator.importBufferResource(', '    a740Imported = true;\n    auto storage = allocator.importBufferResource(')]),
        'src/dxvk/dxvk_device.cpp': ('2220141e0829174f', 'fd367f1d8bf3832c', '3d5499ef2a9752b4', [('    m_submissionQueue.submit(submitInfo, submissionId);\n\n    std::lock_guard<sync::Spinlock> statLock(m_statLock);\n    m_statCounters.merge(commandList->statCounters());', '    // Finish can reset the list as soon as it is handed off.\n    { std::lock_guard<sync::Spinlock> statLock(m_statLock);\n      m_statCounters.merge(commandList->statCounters());\n    }\n    if (submissionId && commandList->a740Write)\n      a740Written.store(submissionId, std::memory_order_relaxed);\n    m_submissionQueue.submit(submitInfo, submissionId);')]),
        'src/dxvk/dxvk_device.h': ('59dd710c2752236b', 'c71ffe94de479cce', '6a528604643cad96', [('    uint64_t publishedSubmission() const {', '    std::atomic<uint64_t> a740Target{0}, a740Inline{0}, a740Written{0};\n\n    uint64_t publishedSubmission() const {')]),
        'src/d3d11/d3d11_context_imm.h': ('199ccd0a21fc9cd9', '8af9c5058a54a1ff', '2898ceddfedb7861', [('    HRESULT FlushForPublication(UINT flags);', '    HRESULT FlushForPublication(UINT flags, bool ddi);\n    struct FlushStats {\n      unsigned dirty=0, inflight=0, other=0, skip=0, fused=0, failed=0, submits=0;\n      uint64_t syncNs=0, fusedNs=0;\n    };\n    std::atomic<uint64_t> flushCount{0};\n    FlushStats flushStats;\n')]),
    }
    # P5: extend the P4 header overlay, including upgrades from completed P4.
    imm = 'src/d3d11/d3d11_context_imm.h'
    raw, mid, old, base = overlay[imm]
    upgrade = digest((root/imm).read_bytes().decode()) == old
    if upgrade:
        mid, base = old, []
    overlay[imm] = (raw, mid, '0f4f2424c2b40468', base + [
        ('      uint64_t syncNs=0, fusedNs=0;', """      uint64_t syncNs=0, fusedNs=0, execNs=0, waitNs=0, csNs=0;
      unsigned cs[DxvkCsThread::CsReasonCount] = {};
    };
    struct FlushProbe {
      bool fuse = false;
      uint8_t reason = DxvkCsThread::CsOther;
      uint64_t waitNs = 0, csNs = 0;"""),
        ('            BOOL                        Synchronize);',
         '            BOOL                        Synchronize,\n            FlushProbe*                 probe = nullptr);'),
        ('      return m_multithread.AcquireLock();',
         '      m_csThread.checkNotBorrower();\n      return m_multithread.AcquireLock();'),
    ])
    overlay['src/dxvk/dxvk_cs.h'] = ('af4ca3749a3eba1d', '0b67f3c39e77f0dc', '74ac703f76d2bac6', [
        ('    ~DxvkCsThread();', """    ~DxvkCsThread();

    enum InlineReason : uint8_t {
      CsInline, CsUnparked, CsBusy, CsOrdNonempty, CsHpNonempty,
      CsSeqBehind, CsOther, CsReasonCount
    };

    // Zero: caller retains the chunk. Nonzero: consumed, even on device loss.
    uint64_t tryDispatchInline(DxvkCsChunkRef&& chunk, uint8_t* missReason = nullptr);

    void checkNotBorrower() const {
      if (unlikely(s_inline == this))
        throw DxvkError("Reentrant CS wait or immediate context access");
    }"""),
        ('    dxvk::thread                m_thread;', """    bool m_parked = false, m_borrowed = false, m_touched = false;
    inline static thread_local const DxvkCsThread* s_inline = nullptr;
    void failCs();
    dxvk::thread                m_thread;"""),
    ])
    overlay['src/dxvk/dxvk_cs.cpp'] = ('a336e033437dd671', '1bcc6e3bcd718503', 'b8c6c577743db850', [
        # A throwing command must leave reset() a valid, undestroyed suffix.
        ('        cmd->exec(ctx);\n        cmd->~DxvkCsCmd();',
         '        cmd->exec(ctx);\n        m_head = next;\n        cmd->~DxvkCsCmd();'),
        ('    m_chunks.push_back(chunk);', """    try {
      m_chunks.push_back(chunk);
    } catch (...) {
      delete chunk; // Recycling is optional, including during unwinding.
    }"""),
        ('  uint64_t DxvkCsThread::dispatchChunk(DxvkCsChunkRef&& chunk) {', """  void DxvkCsThread::failCs() {
    m_device->markDeviceLost();
    std::vector<DxvkCsQueuedChunk> ordered, high;
    {
      std::lock_guard lock(m_mutex);
      m_failed.store(true);
      ordered.swap(m_queueOrdered.queue);
      high.swap(m_queueHighPrio.queue);
      m_hasHighPrio.store(false);
    }
    {
      std::lock_guard lock(m_counterMutex);
      m_seqOrdered.store(~0ull);
      m_seqHighPrio.store(~0ull);
    }
    m_condOnSync.notify_all();
    // Destroy queued references outside both locks.
  }


  uint64_t DxvkCsThread::tryDispatchInline(DxvkCsChunkRef&& chunk, uint8_t* missReason) {
    std::unique_lock<dxvk::mutex> lock(m_mutex);
    InlineReason reason = CsInline;
    if (!chunk || chunk->empty() || m_stopped.load() || m_failed.load())
      reason = CsOther;
    else if (m_borrowed || s_inline)
      reason = CsBusy;
    else if (!m_parked)
      reason = CsUnparked;
    else if (!m_queueOrdered.queue.empty())
      reason = CsOrdNonempty;
    else if (!m_queueHighPrio.queue.empty() || m_hasHighPrio.load())
      reason = CsHpNonempty;
    else if (m_seqOrdered.load() != m_queueOrdered.seqDispatch)
      reason = CsSeqBehind;

    if (missReason)
      *missReason = reason;
    if (reason != CsInline)
      return 0;

    const auto seq = ++m_queueOrdered.seqDispatch;
    m_borrowed = m_touched = true;
    lock.unlock();

    s_inline = this;
    try {
      m_context->addStatCtr(DxvkStatCounter::CsChunkCount, 1);
      chunk->executeAll(m_context.ptr());
      {
        std::lock_guard counter(m_counterMutex);
        m_seqOrdered.store(seq);
      }
      m_condOnSync.notify_all();
    } catch (const DxvkError&) {
      failCs();
    } catch (...) {
      failCs();
    }
    chunk = DxvkCsChunkRef();
    s_inline = nullptr;

    lock.lock();
    m_borrowed = false;
    if (!m_parked || !m_queueOrdered.queue.empty() || !m_queueHighPrio.queue.empty()
     || m_stopped.load() || m_failed.load())
      m_condOnAdd.notify_one();
    return seq;
  }


  uint64_t DxvkCsThread::dispatchChunk(DxvkCsChunkRef&& chunk) {
    checkNotBorrower();"""),
        ('      if (wake)\n        m_condOnAdd.notify_one();',
         '      if (wake && m_parked)\n        m_condOnAdd.notify_one();'),
        ('    uint64_t timeline = 0u;', """    if (synchronize)
      checkNotBorrower();
    uint64_t timeline = 0u;"""),
        ('      auto& q = getQueue(queue);', """      bool wake = m_parked && m_queueOrdered.queue.empty() && m_queueHighPrio.queue.empty();
      auto& q = getQueue(queue);"""),
        ('      m_condOnAdd.notify_one();\n\n      if (queue ==',
         '      if (wake)\n        m_condOnAdd.notify_one();\n\n      if (queue =='),
        ("""      // We don't need to lock the queue here, if synchronization
      // happens while another thread is submitting then there is
      // an inherent race anyway
      if (seq == SynchronizeAll)
        seq = m_queueOrdered.seqDispatch;""", """      if (seq == SynchronizeAll) {
        std::lock_guard lock(m_mutex);
        seq = m_queueOrdered.seqDispatch;
      }
      if (seq <= m_seqOrdered.load())
        return;
      checkNotBorrower();"""),
        ("""          auto pred = [this] { return
              !m_queueOrdered.queue.empty()
              || !m_queueHighPrio.queue.empty()
              || m_stopped.load();
          };

          if (unlikely(!pred())) {
            auto t0 = dxvk::high_resolution_clock::now();

            m_condOnAdd.wait(lock, [&] {
              return pred();
            });

            auto t1 = dxvk::high_resolution_clock::now();
            m_device->addStatCtr(DxvkStatCounter::CsIdleTicks, std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count());
          }""", """          if (m_stopped.load() || m_failed.load())
            return;
          while (m_queueOrdered.queue.empty() && m_queueHighPrio.queue.empty()) {
            auto t0 = dxvk::high_resolution_clock::now();
            m_touched = false;
            m_parked = true;
            m_condOnAdd.wait(lock);
            m_parked = false;
            while (m_borrowed)
              m_condOnAdd.wait(lock);
            if (m_stopped.load() || m_failed.load())
              return;
            if (!m_touched) {
              auto dt = dxvk::high_resolution_clock::now() - t0;
              m_device->addStatCtr(DxvkStatCounter::CsIdleTicks,
                std::chrono::duration_cast<std::chrono::microseconds>(dt).count());
            }
          }"""),
        ("""      m_device->markDeviceLost();
    } catch (...) {
      Logger::err("Unknown exception on CS thread!");
      m_device->markDeviceLost();
    }

    ordered.clear();
    highPrio.clear();

    if (!m_stopped.load()) {
      { std::unique_lock<dxvk::mutex> lock(m_mutex);
        m_failed.store(true);
        m_queueOrdered.queue.clear();
        m_queueHighPrio.queue.clear();
      }
      { std::lock_guard lock(m_counterMutex);
        m_seqOrdered.store(~0ull);
        m_seqHighPrio.store(~0ull);
        m_condOnSync.notify_all();
      }
    }""", """      failCs();
    } catch (...) {
      Logger::err("Unknown exception on CS thread!");
      failCs();
    }"""),
    ])
    overlay['src/d3d11/d3d11_context_imm.cpp'] = ('ad625bb294c6a2f3', 'ad625bb294c6a2f3', '1b366a674d6f359e', [
        ('          BOOL                        Synchronize) {\n    // Exit early', """          BOOL                        Synchronize,
          FlushProbe*                 probe) {
    m_csThread.checkNotBorrower();
    auto wait = [this, probe] (uint64_t id) {
      using Clock = dxvk::high_resolution_clock;
      auto t = probe ? Clock::now() : Clock::time_point();
      m_device->waitForSubmission(id);
      if (probe)
        probe->waitNs = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t).count();
    };
    // Exit early"""),
        ('        m_device->waitForSubmission(m_submissionId);', '        wait(m_submissionId);'),
        ('      m_device->waitForSubmission(submissionId);', '      wait(submissionId);'),
        ('    FlushCsChunk();\n\n    // Notify flush tracker', """    if (probe && !m_csChunk->empty()) {
      // Only the final EmitCs<false> has completed. Overflow went through EmitCsChunk.
      m_csData = nullptr;
      m_csDataType = D3D11CmdType::None;
      m_parent->FlushInitCommands();
      auto chunk = std::exchange(m_csChunk, AllocCsChunk());
      if (probe->fuse)
        m_device->a740Target.store(submissionId, std::memory_order_relaxed);
      auto t = dxvk::high_resolution_clock::now();
      auto seq = m_csThread.tryDispatchInline(std::move(chunk), &probe->reason);
      if (seq) {
        probe->csNs = std::chrono::duration_cast<std::chrono::nanoseconds>(
          dxvk::high_resolution_clock::now() - t).count();
        m_csSeqNum = seq;
      } else {
        m_csSeqNum = m_csThread.dispatchChunk(std::move(chunk));
      }
    } else {
      FlushCsChunk();
    }

    // Notify flush tracker"""),
    ])
    done = set()
    for name,(raw,mid,out,_) in overlay.items():
        path = root/name
        h = digest(path.read_bytes().decode())
        if h == out:
            done.add(path)
        elif h not in (raw,mid):
            raise RuntimeError(f'P4 wrong input {path} {h}')
    def replace_once(path, old, new, label):
        if path not in done and not (upgrade and path == root/imm):
            globals()['replace_once'](path, old, new, label)

    # 1. Enable GPU YCbCr -> RGB matrix for 10-bit P010 / 16-bit P016 video surfaces
    replace_once(
        root / "src/d3d11/d3d11_video.cpp",
        "  bool D3D11VideoProcessorView::IsYCbCrFormat(DXGI_FORMAT Format) {\n"
        "    static const std::array<DXGI_FORMAT, 3> s_formats = {{\n"
        "      DXGI_FORMAT_NV12,\n"
        "      DXGI_FORMAT_YUY2,\n"
        "      DXGI_FORMAT_AYUV,\n"
        "    }};\n",
        "  bool D3D11VideoProcessorView::IsYCbCrFormat(DXGI_FORMAT Format) {\n"
        "    static const std::array<DXGI_FORMAT, 5> s_formats = {{\n"
        "      DXGI_FORMAT_NV12,\n"
        "      DXGI_FORMAT_P010,\n"
        "      DXGI_FORMAT_P016,\n"
        "      DXGI_FORMAT_YUY2,\n"
        "      DXGI_FORMAT_AYUV,\n"
        "    }};\n",
        "d3d11_video.cpp: treat P010 & P016 as YCbCr in GPU VideoProcessor",
    )

    # 2a. External VkImage tiling / initialLayout / sharing handling in D3D11CommonTexture
    replace_once(
        root / "src/d3d11/d3d11_texture.cpp",
        "  : m_interface(pInterface), m_device(pDevice), m_dimension(Dimension), m_desc(*pDesc),\n"
        "    m_11on12(p11on12Info ? *p11on12Info : D3D11_ON_12_RESOURCE_INFO()), m_dxgiUsage(DxgiUsage) {\n",
        "  : m_interface(pInterface), m_device(pDevice), m_dimension(Dimension), m_desc(*pDesc),\n"
        "    m_11on12(p11on12Info ? *p11on12Info : D3D11_ON_12_RESOURCE_INFO()),\n"
        "    m_dxgiUsage(DxgiUsage & ~0x60000000u) {\n",
        "d3d11_texture.cpp: mask Adreno740 import hint bits out of m_dxgiUsage",
    )

    replace_once(
        root / "src/d3d11/d3d11_texture.cpp",
        "    imageInfo.tiling          = VK_IMAGE_TILING_OPTIMAL;\n"
        "    imageInfo.layout          = VK_IMAGE_LAYOUT_GENERAL;\n"
        "    imageInfo.initialLayout   = VK_IMAGE_LAYOUT_UNDEFINED;\n"
        "    imageInfo.shared          = vkImage != VK_NULL_HANDLE;\n"
        "\n"
        "    // Normalise hSharedhandle to INVALID_HANDLE_VALUE to allow passing in nullptr\n"
        "    if (hSharedHandle == nullptr)\n"
        "      hSharedHandle = INVALID_HANDLE_VALUE;\n"
        "\n"
        "    const auto sharingFlags = D3D11_RESOURCE_MISC_SHARED|D3D11_RESOURCE_MISC_SHARED_NTHANDLE|D3D11_RESOURCE_MISC_SHARED_KEYEDMUTEX;\n"
        "\n"
        "    if (m_desc.MiscFlags & sharingFlags) {\n",
        "    const bool extLinear = (vkImage != VK_NULL_HANDLE) && ((DxgiUsage & 0x40000000u) != 0u);\n"
        "    const bool extOpened = (vkImage != VK_NULL_HANDLE) && ((DxgiUsage & 0x20000000u) != 0u);\n"
        "    imageInfo.tiling          = extLinear ? VK_IMAGE_TILING_LINEAR : VK_IMAGE_TILING_OPTIMAL;\n"
        "    imageInfo.layout          = VK_IMAGE_LAYOUT_GENERAL;\n"
        "    imageInfo.initialLayout   = extOpened ? VK_IMAGE_LAYOUT_GENERAL : VK_IMAGE_LAYOUT_UNDEFINED;\n"
        "    imageInfo.shared          = vkImage != VK_NULL_HANDLE;\n"
        "\n"
        "    // Normalise hSharedhandle to INVALID_HANDLE_VALUE to allow passing in nullptr\n"
        "    if (hSharedHandle == nullptr)\n"
        "      hSharedHandle = INVALID_HANDLE_VALUE;\n"
        "\n"
        "    const auto sharingFlags = D3D11_RESOURCE_MISC_SHARED|D3D11_RESOURCE_MISC_SHARED_NTHANDLE|D3D11_RESOURCE_MISC_SHARED_KEYEDMUTEX;\n"
        "\n"
        "    if (vkImage == VK_NULL_HANDLE && (m_desc.MiscFlags & sharingFlags)) {\n",
        "d3d11_texture.cpp: preserve tiling & GENERAL initialLayout on external KMD VkImage",
    )

    replace_once(
        root / "src/d3d11/d3d11_texture.cpp",
        "    // Some image formats (i.e. the R32G32B32 ones) are\n"
        "    // only supported with linear tiling on most GPUs\n"
        "    if (!CheckImageSupport(&imageInfo, VK_IMAGE_TILING_OPTIMAL))\n"
        "      imageInfo.tiling = VK_IMAGE_TILING_LINEAR;\n",
        "    // Some image formats (i.e. the R32G32B32 ones) are\n"
        "    // only supported with linear tiling on most GPUs\n"
        "    if (vkImage == VK_NULL_HANDLE && !CheckImageSupport(&imageInfo, VK_IMAGE_TILING_OPTIMAL))\n"
        "      imageInfo.tiling = VK_IMAGE_TILING_LINEAR;\n",
        "d3d11_texture.cpp: do not override external VkImage tiling",
    )

    replace_once(
        root / "src/d3d11/d3d11_texture.cpp",
        "    // We must keep LINEAR images in GENERAL layout, but we\n"
        "    // can choose a better layout for the image based on how\n"
        "    // it is going to be used by the game.\n"
        "    if (imageInfo.tiling == VK_IMAGE_TILING_OPTIMAL && !isMultiPlane && imageInfo.sharing.mode == DxvkSharedHandleMode::None)\n"
        "      imageInfo.layout = OptimizeLayout(imageInfo.usage);\n"
        "\n"
        "    // Check if we can actually create the image\n"
        "    if (!CheckImageSupport(&imageInfo, imageInfo.tiling)) {\n",
        "    // We must keep LINEAR and shared/external images in GENERAL layout, but we\n"
        "    // can choose a better layout for private OPTIMAL images.\n"
        "    if (imageInfo.tiling == VK_IMAGE_TILING_OPTIMAL && !isMultiPlane && !imageInfo.shared && imageInfo.sharing.mode == DxvkSharedHandleMode::None)\n"
        "      imageInfo.layout = OptimizeLayout(imageInfo.usage);\n"
        "\n"
        "    // Check if we can actually create the image (external VkImage is already created)\n"
        "    if (vkImage == VK_NULL_HANDLE && !CheckImageSupport(&imageInfo, imageInfo.tiling)) {\n",
        "d3d11_texture.cpp: keep shared external images in GENERAL and skip redundant support throw",
    )

    # 3. Upstream DXVK enables tilerMode (preferRenderPassOps + preferCachedMemory) on
    #    VK_DRIVER_ID_MESA_TURNIP by default while preserving DXVK_CONFIG="dxvk.tilerMode = False".
    #    Verified clean on Mesa 27.0 Turnip across WinUI 3 / Direct2D / DWM / Edge; no override needed.

    # 4. Normalize eMinF10 alongside eMinF16 in dxbc-spirv signature & IR utilities so
    #    Direct2D min2_8f stage I/O never lowers to illegal 16-bit Input/Output variables
    #    without VK_KHR_16bit_storage storageInputOutput16.
    replace_once(
        root / "subprojects/dxbc-spirv/dxbc/dxbc_signature.h",
        "      case ir::ScalarType::eMinU16: return ir::ScalarType::eU32;\n"
        "      case ir::ScalarType::eMinF16: return ir::ScalarType::eF32;\n"
        "      default: return m_scalarType;\n",
        "      case ir::ScalarType::eMinU16: return ir::ScalarType::eU32;\n"
        "      case ir::ScalarType::eMinF16:\n"
        "      case ir::ScalarType::eMinF10: return ir::ScalarType::eF32;\n"
        "      default: return m_scalarType;\n",
        "dxbc_signature.h: normalize eMinF10 stage I/O signature type to eF32",
    )

    replace_once(
        root / "subprojects/dxbc-spirv/ir/ir_utils.cpp",
        "    case ScalarType::eF16:\n"
        "    case ScalarType::eF32:\n"
        "    case ScalarType::eMinF16:\n"
        "      return ScalarType::eF32;\n",
        "    case ScalarType::eF16:\n"
        "    case ScalarType::eF32:\n"
        "    case ScalarType::eMinF16:\n"
        "    case ScalarType::eMinF10:\n"
        "      return ScalarType::eF32;\n",
        "ir_utils.cpp: normalize eMinF10 in normalizeTypeForConsume",
    )

    replace_once(
        root / "subprojects/dxbc-spirv/ir/ir_utils.cpp",
        "        case ScalarType::eF16:\n"
        "          return normalizeConstantLiteral<float16_t>(src);\n"
        "        case ScalarType::eMinF16:\n"
        "        case ScalarType::eF32:\n"
        "          return normalizeConstantLiteral<float>(src);\n",
        "        case ScalarType::eF16:\n"
        "          return normalizeConstantLiteral<float16_t>(src);\n"
        "        case ScalarType::eMinF16:\n"
        "        case ScalarType::eMinF10:\n"
        "        case ScalarType::eF32:\n"
        "          return normalizeConstantLiteral<float>(src);\n",
        "ir_utils.cpp: handle eMinF10 source constant literal",
    )

    replace_once(
        root / "subprojects/dxbc-spirv/ir/ir_utils.cpp",
        "        case ScalarType::eF16:\n"
        "          return Operand(float16_t(normalizedFloat));\n"
        "        case ScalarType::eMinF16:\n"
        "        case ScalarType::eF32:\n"
        "          return Operand(float(normalizedFloat));\n",
        "        case ScalarType::eF16:\n"
        "          return Operand(float16_t(normalizedFloat));\n"
        "        case ScalarType::eMinF16:\n"
        "        case ScalarType::eMinF10:\n"
        "        case ScalarType::eF32:\n"
        "          return Operand(float(normalizedFloat));\n",
        "ir_utils.cpp: handle eMinF10 destination constant literal",
    )

    replace_once(
        root / "subprojects/dxbc-spirv/ir/ir_utils.h",
        "      case ScalarType::eF16:  return Operand(util::float16_t(value));\n"
        "      case ScalarType::eMinF16:\n"
        "      case ScalarType::eF32:  return Operand(float(value));\n",
        "      case ScalarType::eF16:  return Operand(util::float16_t(value));\n"
        "      case ScalarType::eMinF16:\n"
        "      case ScalarType::eMinF10:\n"
        "      case ScalarType::eF32:  return Operand(float(value));\n",
        "ir_utils.h: handle eMinF10 in makeTypedConstant",
    )

    replace_once(
        root / "subprojects/dxbc-spirv/ir/ir_disasm.cpp",
        "      case ScalarType::eF16: stream << float(float16_t(operand)); return;\n"
        "      case ScalarType::eMinF16:\n"
        "      case ScalarType::eF32: stream << float(operand); return;\n",
        "      case ScalarType::eF16: stream << float(float16_t(operand)); return;\n"
        "      case ScalarType::eMinF16:\n"
        "      case ScalarType::eMinF10:\n"
        "      case ScalarType::eF32: stream << float(operand); return;\n",
        "ir_disasm.cpp: handle eMinF10 constant disassembly",
    )

    # 5. Emulate D3D11.1 Target-Independent Rasterization (TIR) SV_Coverage bitmask expansion
    #    when ForcedSampleCount exceeds actual Vulkan rasterizationSamples on GPUs without
    #    mixed attachment samples / 16x MSAA (fixes Direct2D semi-transparent AA strokes and
    #    Windows 11 Control Center icons rendering at 1/16 opacity).
    replace_once(
        root / "src/d3d11/d3d11_shader.h",
        "  /** Specialization constants */\n"
        "  struct D3D11SpecData {\n"
        "    uint32_t sampleCount = 0u;\n"
        "  };\n",
        "  /** Specialization constants */\n"
        "  struct D3D11SpecData {\n"
        "    uint32_t sampleCount = 0u;\n"
        "    uint32_t forcedCoverageMask = 0u;\n"
        "  };\n",
        "d3d11_shader.h: add forcedCoverageMask spec constant for TIR SV_Coverage emulation",
    )

    replace_once(
        root / "src/d3d11/d3d11_shader.cpp",
        "          case ir::BuiltIn::eSampleCount: {\n"
        "            dxbc_spv_assert(specSampleCount);\n"
        "            rewriteBuiltIn(builder, inputDef, specSampleCount);\n"
        "          } break;\n",
        "          case ir::BuiltIn::eSampleCount: {\n"
        "            dxbc_spv_assert(specSampleCount);\n"
        "            rewriteBuiltIn(builder, inputDef, specSampleCount);\n"
        "          } break;\n"
        "\n"
        "          case ir::BuiltIn::eSampleMask: {\n"
        "            if (shaderStage == ir::ShaderStage::ePixel) {\n"
        "              ir::SsaDef specCoverageMask = builder.add(ir::Op::DclSpecConstant(\n"
        "                ir::ScalarType::eU32, entryPoint, 1u, 0u));\n"
        "              builder.add(ir::Op::DebugName(specCoverageMask, \"vTirCoverageMask\"));\n"
        "              expandSampleMaskBuiltIn(builder, inputDef, specCoverageMask);\n"
        "            }\n"
        "          } break;\n",
        "d3d11_shader.cpp: expand pixel shader SV_Coverage under TIR emulation spec constant",
    )

    replace_once(
        root / "src/d3d11/d3d11_shader.cpp",
        "    static void rewriteBuiltIn(dxbc_spv::ir::Builder& builder, dxbc_spv::ir::SsaDef oldDef, dxbc_spv::ir::SsaDef newDef) {\n",
        "    static void expandSampleMaskBuiltIn(dxbc_spv::ir::Builder& builder, dxbc_spv::ir::SsaDef inputDef, dxbc_spv::ir::SsaDef specMaskDef) {\n"
        "      using namespace dxbc_spv;\n"
        "\n"
        "      small_vector<ir::SsaDef, 32u> uses;\n"
        "      builder.getUses(inputDef, uses);\n"
        "\n"
        "      for (auto use : uses) {\n"
        "        const auto& useOp = builder.getOp(use);\n"
        "\n"
        "        if (useOp.getOpCode() == ir::OpCode::eInputLoad) {\n"
        "          auto loadCopy = useOp;\n"
        "          auto rawDef = builder.addBefore(use, std::move(loadCopy));\n"
        "          auto zeroDef = builder.makeConstant(0u);\n"
        "          auto hasMask = builder.addBefore(use, ir::Op::INe(ir::ScalarType::eBool, specMaskDef, zeroDef));\n"
        "          auto isCovered = builder.addBefore(use, ir::Op::INe(ir::ScalarType::eBool, rawDef, zeroDef));\n"
        "          auto expanded = builder.addBefore(use, ir::Op::Select(ir::ScalarType::eU32, isCovered, specMaskDef, zeroDef));\n"
        "          builder.rewriteOp(use, ir::Op::Select(ir::ScalarType::eU32, hasMask, expanded, rawDef));\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "\n"
        "    static void rewriteBuiltIn(dxbc_spv::ir::Builder& builder, dxbc_spv::ir::SsaDef oldDef, dxbc_spv::ir::SsaDef newDef) {\n",
        "d3d11_shader.cpp: add expandSampleMaskBuiltIn helper",
    )

    replace_once(
        root / "src/d3d11/d3d11_context.cpp",
        "  template<typename ContextType>\n"
        "  void D3D11CommonContext<ContextType>::ApplyRasterizerSampleCount() {\n"
        "    D3D11SpecData specData = {};\n"
        "    specData.sampleCount = m_state.om.sampleCount;\n"
        "\n"
        "    if (unlikely(!specData.sampleCount)) {\n"
        "      specData.sampleCount = m_state.rs.state\n"
        "        ? m_state.rs.state->Desc().ForcedSampleCount\n"
        "        : 0u;\n"
        "\n"
        "      if (!specData.sampleCount)\n"
        "        specData.sampleCount = 1u;\n"
        "    }\n"
        "\n"
        "    EmitCs([\n"
        "      cSpecData = specData\n"
        "    ] (DxvkContext* ctx) {\n"
        "      ctx->setSpecConstants(VK_PIPELINE_BIND_POINT_GRAPHICS,\n"
        "        0u, sizeof(cSpecData), &cSpecData);\n"
        "    });\n"
        "  }\n",
        "  template<typename ContextType>\n"
        "  void D3D11CommonContext<ContextType>::ApplyRasterizerSampleCount() {\n"
        "    D3D11SpecData specData = {};\n"
        "    uint32_t forcedSampleCount = m_state.rs.state\n"
        "      ? m_state.rs.state->Desc().ForcedSampleCount\n"
        "      : 0u;\n"
        "    specData.sampleCount = m_state.om.sampleCount;\n"
        "\n"
        "    if (unlikely(!specData.sampleCount)) {\n"
        "      specData.sampleCount = forcedSampleCount ? forcedSampleCount : 1u;\n"
        "    }\n"
        "\n"
        "    if (unlikely(forcedSampleCount > 1u && forcedSampleCount <= 32u)) {\n"
        "      const auto& dxvkDev = m_parent->GetDXVKDevice();\n"
        "      bool hasMixed = dxvkDev->features().amdMixedAttachmentSamples\n"
        "                   || dxvkDev->features().nvFramebufferMixedSamples;\n"
        "      uint32_t actualSamples = m_state.om.sampleCount;\n"
        "      if (!actualSamples || (hasMixed && forcedSampleCount > actualSamples)) {\n"
        "        VkSampleCountFlags supported = dxvkDev->properties().core.properties.limits.framebufferNoAttachmentsSampleCounts;\n"
        "        uint32_t clamped = forcedSampleCount;\n"
        "        while (clamped > 1u && !(supported & clamped))\n"
        "          clamped >>= 1u;\n"
        "        actualSamples = clamped;\n"
        "      }\n"
        "      if (actualSamples == 1u && forcedSampleCount > 1u) {\n"
        "        specData.forcedCoverageMask = (forcedSampleCount >= 32u)\n"
        "          ? 0xffffffffu\n"
        "          : ((1u << forcedSampleCount) - 1u);\n"
        "      }\n"
        "    }\n"
        "\n"
        "    EmitCs([\n"
        "      cSpecData = specData\n"
        "    ] (DxvkContext* ctx) {\n"
        "      ctx->setSpecConstants(VK_PIPELINE_BIND_POINT_GRAPHICS,\n"
        "        0u, sizeof(cSpecData) / sizeof(uint32_t), &cSpecData);\n"
        "    });\n"
        "  }\n",
        "d3d11_context.cpp: populate forcedCoverageMask spec constant for emulated TIR",
    )

    # 6. Prevent self-deadlocks in DxvkSubmissionQueue and hung fence waiters in DxvkFence
    #    when the WDDM adapter stops/restarts (Disable-PnpDevice / TDR) and Turnip returns
    #    VK_ERROR_UNKNOWN or VK_ERROR_DEVICE_LOST from vkWaitSemaphores / vkQueueSubmit.
    replace_once(
        root / "src/dxvk/dxvk_queue.cpp",
        "      if (entry.timeline)\n"
        "        m_submitTimeline.signal(entry.timeline);\n"
        "\n"
        "      if (status == VK_ERROR_DEVICE_LOST && m_checkpoints)\n"
        "        m_checkpoints->printHangInfo();\n"
        "\n"
        "      // On success, pass it on to the queue thread\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "\n"
        "        bool doForward = (status == VK_SUCCESS) ||\n"
        "          (entry.present.presenter && status != VK_ERROR_DEVICE_LOST);\n"
        "\n"
        "        if (doForward) {\n"
        "          m_finishQueue.push(std::move(entry));\n"
        "        } else {\n"
        "          Logger::err(str::format(\"DxvkSubmissionQueue: Command submission failed: \", status));\n"
        "          m_lastError = status;\n"
        "\n"
        "          if (status != VK_ERROR_DEVICE_LOST)\n"
        "            m_device->waitForIdle();\n"
        "        }\n"
        "\n"
        "        m_submitQueue.pop();\n"
        "        m_submitCond.notify_all();\n"
        "      }\n",
        "      // Publish and wake the finish thread and submission waiters together.\n"
        "      bool doForward = (status == VK_SUCCESS) ||\n"
        "        (entry.present.presenter && status != VK_ERROR_DEVICE_LOST);\n"
        "\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "\n"
        "        if (doForward) {\n"
        "          if (entry.timeline > publishedSubmission())\n"
        "            m_submitTimeline.store(entry.timeline, std::memory_order_release);\n"
        "          m_finishQueue.push(std::move(entry));\n"
        "        } else {\n"
        "          // Never call m_device->waitForIdle() while holding m_mutex (self-deadlock).\n"
        "          markDeviceLostLocked();\n"
        "        }\n"
        "\n"
        "        m_submitQueue.pop();\n"
        "      }\n"
        "      m_submitCond.notify_all();\n"
        "\n"
        "      if (status == VK_ERROR_DEVICE_LOST && m_checkpoints)\n"
        "        m_checkpoints->printHangInfo();\n"
        "      if (!doForward)\n"
        "        Logger::err(str::format(\"DxvkSubmissionQueue: Command submission failed: \", status));\n"
        "\n"
        "      if (!doForward && entry.submit.cmdList != nullptr) {\n"
        "        entry.submit.cmdList->notifyObjects();\n"
        "        entry.submit.cmdList->reset();\n"
        "        m_device->recycleCommandList(entry.submit.cmdList);\n"
        "      }\n",
        "dxvk_queue.cpp: avoid submitCmdLists waitForIdle self-deadlock and notify dropped cmdLists",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.cpp",
        "        if (status != VK_SUCCESS) {\n"
        "          m_lastError = status;\n"
        "\n"
        "          if (status != VK_ERROR_DEVICE_LOST)\n"
        "            m_device->waitForIdle();\n"
        "        }\n",
        "        if (status != VK_SUCCESS) {\n"
        "          // Never call m_device->waitForIdle() inside finishCmdLists(): m_finishQueue\n"
        "          // still holds this entry until popped below, so waitForIdle() unconditionally\n"
        "          // self-deadlocks when vkWaitSemaphores returns VK_ERROR_UNKNOWN on adapter stop.\n"
        "          markDeviceLost();\n"
        "        }\n",
        "dxvk_queue.cpp: avoid finishCmdLists waitForIdle self-deadlock on VK_ERROR_UNKNOWN",
    )

    replace_once(
        root / "src/dxvk/dxvk_fence.h",
        "    bool                            m_running    = false;\n",
        "    bool                            m_running    = false;\n"
        "    bool                            m_lost       = false;\n",
        "dxvk_fence.h: track device-lost fence state",
    )

    replace_once(
        root / "src/dxvk/dxvk_fence.cpp",
        "  void DxvkFence::enqueueWait(uint64_t value, DxvkFenceEvent&& event) {\n"
        "    if (value > getValue()) {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      m_queue.emplace(value, std::move(event));\n",
        "  void DxvkFence::enqueueWait(uint64_t value, DxvkFenceEvent&& event) {\n"
        "    if (value > getValue()) {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      if (m_lost) {\n"
        "        lock.unlock();\n"
        "        event();\n"
        "        return;\n"
        "      }\n"
        "      m_queue.emplace(value, std::move(event));\n",
        "dxvk_fence.cpp: immediately signal enqueueWait once fence is lost",
    )

    replace_once(
        root / "src/dxvk/dxvk_fence.cpp",
        "      if (vr != VK_SUCCESS) {\n"
        "        Logger::err(str::format(\"Failed to query semaphore value: \", vr));\n"
        "        return;\n"
        "      }\n",
        "      if (vr != VK_SUCCESS) {\n"
        "        Logger::err(str::format(\"Failed to query semaphore value: \", vr));\n"
        "        m_lost = true;\n"
        "        while (!m_queue.empty()) {\n"
        "          m_queue.top().event();\n"
        "          m_queue.pop();\n"
        "        }\n"
        "        return;\n"
        "      }\n",
        "dxvk_fence.cpp: drain queued waiters when vkGetSemaphoreCounterValue fails",
    )

    replace_once(
        root / "src/dxvk/dxvk_fence.cpp",
        "      if (vr != VK_SUCCESS && vr != VK_TIMEOUT) {\n"
        "        Logger::err(str::format(\"Failed to wait for semaphore: \", vr));\n"
        "        return;\n"
        "      }\n",
        "      if (vr != VK_SUCCESS && vr != VK_TIMEOUT) {\n"
        "        Logger::err(str::format(\"Failed to wait for semaphore: \", vr));\n"
        "        lock.lock();\n"
        "        m_lost = true;\n"
        "        while (!m_queue.empty()) {\n"
        "          m_queue.top().event();\n"
        "          m_queue.pop();\n"
        "        }\n"
        "        return;\n"
        "      }\n",
        "dxvk_fence.cpp: drain queued waiters when vkWaitSemaphores fails",
    )

    replace_once(
        root / "src/dxvk/dxvk_fence.cpp",
        "  uint64_t DxvkFence::getValue() {\n"
        "    uint64_t value = 0;\n"
        "    VkResult vr = m_vkd->vkGetSemaphoreCounterValue(m_vkd->device(), m_semaphore, &value);\n"
        "    if (vr != VK_SUCCESS) {\n"
        "      Logger::err(str::format(\"Failed to query semaphore value: \", vr));\n"
        "    }\n"
        "    return value;\n"
        "  }\n",
        "  uint64_t DxvkFence::getValue() {\n"
        "    uint64_t value = 0;\n"
        "    VkResult vr = m_vkd->vkGetSemaphoreCounterValue(m_vkd->device(), m_semaphore, &value);\n"
        "    if (vr != VK_SUCCESS) {\n"
        "      Logger::err(str::format(\"Failed to query semaphore value: \", vr));\n"
        "      return ~0ull;\n"
        "    }\n"
        "    return value;\n"
        "  }\n",
        "dxvk_fence.cpp: return UINT64_MAX on failed semaphore query per D3D11Fence spec",
    )

    replace_once(
        root / "src/d3d11/d3d11_context_imm.h",
        "    friend class D3D11VideoContext;\n"
        "    friend class D3D11DXGIKeyedMutex;\n",
        "    friend class D3D11VideoContext;\n"
        "    friend class D3D11DXGIKeyedMutex;\n"
        "    friend struct A740DxvkVideoBridge;\n",
        "d3d11_context_imm.h: grant A740DxvkVideoBridge friend access for zero-copy GPU video copy",
    )

    # 8. Prevent permanent UI thread deadlocks (ShellHost / DComp / XAML / Taskmgr)
    #    when a WDDM TDR or adapter restart causes DxvkCsThread::threadFunc() to
    #    catch a DxvkError and exit: mark device lost, clear pending chunks, and
    #    wake all current/future synchronize()/injectChunk() waiters immediately.
    replace_once(
        root / "src/util/sync/sync_signal.h",
        "    void signal(uint64_t value) {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      m_value.store(value, std::memory_order_release);\n"
        "      m_cond.notify_all();\n"
        "    }\n"
        "    \n"
        "    void wait(uint64_t value) {\n"
        "      if (value <= m_value.load(std::memory_order_acquire))\n"
        "        return;\n"
        "\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      m_cond.wait(lock, [this, value] {\n"
        "        return value <= m_value.load(std::memory_order_acquire);\n"
        "      });\n"
        "    }\n",
        "    void signal(uint64_t value) {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      if (value > m_value.load(std::memory_order_acquire))\n"
        "        m_value.store(value, std::memory_order_release);\n"
        "      m_cond.notify_all();\n"
        "    }\n"
        "    \n"
        "    void wait(uint64_t value) {\n"
        "      if (value <= m_value.load(std::memory_order_acquire))\n"
        "        return;\n"
        "\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      m_cond.wait(lock, [this, value] {\n"
        "        return value <= m_value.load(std::memory_order_acquire);\n"
        "      });\n"
        "    }\n"
        "\n"
        "    bool waitFor(uint64_t value, uint32_t timeoutMs) {\n"
        "      if (value <= m_value.load(std::memory_order_acquire))\n"
        "        return true;\n"
        "\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      return m_cond.wait_for(lock, std::chrono::milliseconds(timeoutMs), [this, value] {\n"
        "        return value <= m_value.load(std::memory_order_acquire);\n"
        "      });\n"
        "    }\n",
        "sync_signal.h: monotonic Fence::signal and timed waitFor helper",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.h",
        "    VkResult getLastError() const {\n"
        "      return m_lastError.load();\n"
        "    }\n",
        "    VkResult getLastError() const {\n"
        "      return m_lastError.load();\n"
        "    }\n"
        "\n"
        "    uint64_t publishedSubmission() const {\n"
        "      return m_submitTimeline.load(std::memory_order_acquire);\n"
        "    }\n"
        "\n"
        "    void markDeviceLost() {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      markDeviceLostLocked();\n"
        "      m_submitCond.notify_all();\n"
        "    }\n",
        "dxvk_queue.h: markDeviceLost unblocks submitTimeline and finish/submit conds",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.h",
        "    template<typename Pred>\n"
        "    void synchronizeUntil(const Pred& pred) {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      m_finishCond.wait(lock, pred);\n"
        "    }\n",
        "    template<typename Pred>\n"
        "    void synchronizeUntil(const Pred& pred) {\n"
        "      std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      m_finishCond.wait(lock, [this, &pred] {\n"
        "        return m_lastError.load() != VK_SUCCESS || pred();\n"
        "      });\n"
        "    }\n",
        "dxvk_queue.h: unblock synchronizeUntil on device lost",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.cpp",
        "    m_finishCond.wait(lock, [this] {\n"
        "      return m_submitQueue.size() + m_finishQueue.size() <= MaxNumQueuedCommandBuffers;\n"
        "    });\n",
        "    m_finishCond.wait(lock, [this] {\n"
        "      return m_lastError.load() != VK_SUCCESS ||\n"
        "             m_submitQueue.size() + m_finishQueue.size() <= MaxNumQueuedCommandBuffers;\n"
        "    });\n",
        "dxvk_queue.cpp: unblock submit() throttle wait on device lost",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.cpp",
        "  void DxvkSubmissionQueue::synchronizeSubmission(uint64_t submissionId) {\n"
        "    m_submitTimeline.wait(submissionId);\n"
        "  }\n",
        "  void DxvkSubmissionQueue::synchronizeSubmission(uint64_t submissionId) {\n"
        "    if (publishedSubmission() >= submissionId)\n"
        "      return;\n"
        "    std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "    m_submitCond.wait(lock, [this, submissionId] {\n"
        "      return publishedSubmission() >= submissionId;\n"
        "    });\n"
        "  }\n",
        "dxvk_queue.cpp: share submit condition with publication waiters",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.h",
        "    sync::Fence                 m_submitTimeline;\n",
        "    std::atomic<uint64_t>       m_submitTimeline = { 0ull };\n"
        "\n"
        "    // All writers hold m_mutex. Loss is terminal, even for a late success.\n"
        "    void markDeviceLostLocked() {\n"
        "      m_lastError.store(VK_ERROR_DEVICE_LOST);\n"
        "      m_submitTimeline.store(~0ull, std::memory_order_release);\n"
        "      m_finishCond.notify_all();\n"
        "    }\n",
        "dxvk_queue.h: publish loss before waking any waiters",
    )

    replace_once(
        root / "src/d3d11/d3d11_context_imm.h",
        "    void ExecuteFlush(\n",
        "    HRESULT FlushForPublication(UINT flags);\n\n"
        "    void ExecuteFlush(\n",
        "d3d11_context_imm.h: expose locked publication to the UMD",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.cpp",
        "      auto& entry = m_queueOrdered.queue.emplace_back();\n"
        "      entry.chunk = std::move(chunk);\n"
        "      entry.seq = seq;\n"
        "\n"
        "      m_condOnAdd.notify_one();\n",
        "      bool wake = m_queueOrdered.queue.empty() && m_queueHighPrio.queue.empty();\n"
        "      auto& entry = m_queueOrdered.queue.emplace_back();\n"
        "      entry.chunk = std::move(chunk);\n"
        "      entry.seq = seq;\n"
        "\n"
        "      if (wake)\n"
        "        m_condOnAdd.notify_one();\n",
        "dxvk_cs.cpp: only wake the CS worker on empty-to-nonempty dispatch",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.cpp",
        "    m_submitQueue.push(std::move(entry));\n"
        "    m_appendCond.notify_all();\n",
        "    m_submitQueue.push(std::move(entry));\n"
        "    if (m_submitQueue.size() == 1)\n"
        "      m_appendCond.notify_one();\n",
        "dxvk_queue.cpp: wake the sole submit worker only for the first entry",
    )

    replace_once(
        root / "src/dxvk/dxvk_device.cpp",
        "  void DxvkDevice::waitForFence(sync::Fence& fence, uint64_t value) {\n"
        "    if (fence.value() >= value)\n"
        "      return;\n"
        "\n"
        "    auto t0 = dxvk::high_resolution_clock::now();\n"
        "\n"
        "    fence.wait(value);\n",
        "  void DxvkDevice::waitForFence(sync::Fence& fence, uint64_t value) {\n"
        "    if (fence.value() >= value || getDeviceStatus() != VK_SUCCESS)\n"
        "      return;\n"
        "\n"
        "    auto t0 = dxvk::high_resolution_clock::now();\n"
        "\n"
        "    while (!fence.waitFor(value, 50u)) {\n"
        "      if (getDeviceStatus() != VK_SUCCESS)\n"
        "        return;\n"
        "    }\n",
        "dxvk_device.cpp: abort waitForFence promptly on device lost",
    )

    replace_once(
        root / "src/d3d11/d3d11_initializer.cpp",
        "        lock.unlock();\n"
        "        m_memorySignal->wait(targetValue);\n"
        "        lock.lock();\n",
        "        if (m_device->getDeviceStatus() != VK_SUCCESS)\n"
        "          break;\n"
        "        lock.unlock();\n"
        "        while (!m_memorySignal->waitFor(targetValue, 50u)) {\n"
        "          if (m_device->getDeviceStatus() != VK_SUCCESS)\n"
        "            break;\n"
        "        }\n"
        "        lock.lock();\n"
        "        if (m_device->getDeviceStatus() != VK_SUCCESS)\n"
        "          break;\n",
        "d3d11_initializer.cpp: abort AllocStagingBuffer fence wait on device lost",
    )

    replace_once(
        root / "src/dxvk/dxvk_device.h",
        "    VkResult getDeviceStatus() const {\n"
        "      return m_submissionQueue.getLastError();\n"
        "    }\n",
        "    VkResult getDeviceStatus() const {\n"
        "      return m_submissionQueue.getLastError();\n"
        "    }\n"
        "\n"
        "    void drainSubmissions() {\n"
        "      m_submissionQueue.waitForIdle();\n"
        "    }\n"
        "\n"
        "    uint64_t publishedSubmission() const {\n"
        "      return m_submissionQueue.publishedSubmission();\n"
        "    }\n"
        "\n"
        "    void markDeviceLost() {\n"
        "      m_submissionQueue.markDeviceLost();\n"
        "    }\n",
        "dxvk_device.h: add markDeviceLost() helper",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.h",
        "    std::atomic<bool>           m_stopped     = { false };\n"
        "    std::atomic<bool>           m_hasHighPrio = { false };\n",
        "    std::atomic<bool>           m_stopped     = { false };\n"
        "    std::atomic<bool>           m_failed      = { false };\n"
        "    std::atomic<bool>           m_hasHighPrio = { false };\n",
        "dxvk_cs.h: track CS thread abnormal exit state",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.cpp",
        "  uint64_t DxvkCsThread::dispatchChunk(DxvkCsChunkRef&& chunk) {\n"
        "    uint64_t seq;\n"
        "\n"
        "    { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      seq = ++m_queueOrdered.seqDispatch;\n",
        "  uint64_t DxvkCsThread::dispatchChunk(DxvkCsChunkRef&& chunk) {\n"
        "    if (unlikely(m_failed.load()))\n"
        "      return m_seqOrdered.load();\n"
        "\n"
        "    uint64_t seq;\n"
        "\n"
        "    { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      if (unlikely(m_failed.load()))\n"
        "        return m_seqOrdered.load();\n"
        "\n"
        "      seq = ++m_queueOrdered.seqDispatch;\n",
        "dxvk_cs.cpp: drop chunks immediately if CS thread already failed",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.cpp",
        "  void DxvkCsThread::injectChunk(DxvkCsQueue queue, DxvkCsChunkRef&& chunk, bool synchronize) {\n"
        "    uint64_t timeline = 0u;\n"
        "\n"
        "    { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      auto& q = getQueue(queue);\n",
        "  void DxvkCsThread::injectChunk(DxvkCsQueue queue, DxvkCsChunkRef&& chunk, bool synchronize) {\n"
        "    if (unlikely(m_failed.load()))\n"
        "      return;\n"
        "\n"
        "    uint64_t timeline = 0u;\n"
        "\n"
        "    { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "      if (unlikely(m_failed.load()))\n"
        "        return;\n"
        "\n"
        "      auto& q = getQueue(queue);\n",
        "dxvk_cs.cpp: skip injectChunk if CS thread already failed",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.cpp",
        "      m_condOnSync.wait(lock, [this, queue, timeline] {\n"
        "        return getCounter(queue).load() >= timeline;\n"
        "      });\n",
        "      m_condOnSync.wait(lock, [this, queue, timeline] {\n"
        "        return m_failed.load() || getCounter(queue).load() >= timeline;\n"
        "      });\n",
        "dxvk_cs.cpp: unblock injectChunk waiter if CS thread fails",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.cpp",
        "  void DxvkCsThread::synchronize(uint64_t seq) {\n"
        "    // Avoid locking if we know the sync is a no-op, may\n"
        "    // reduce overhead if this is being called frequently\n"
        "    if (seq > m_seqOrdered.load()) {\n"
        "      // We don't need to lock the queue here, if synchronization\n"
        "      // happens while another thread is submitting then there is\n"
        "      // an inherent race anyway\n"
        "      if (seq == SynchronizeAll)\n"
        "        seq = m_queueOrdered.seqDispatch;\n"
        "\n"
        "      auto t0 = dxvk::high_resolution_clock::now();\n"
        "\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_counterMutex);\n"
        "        m_condOnSync.wait(lock, [this, seq] {\n"
        "          return m_seqOrdered.load() >= seq;\n"
        "        });\n"
        "      }\n",
        "  void DxvkCsThread::synchronize(uint64_t seq) {\n"
        "    if (unlikely(m_failed.load()))\n"
        "      return;\n"
        "\n"
        "    // Avoid locking if we know the sync is a no-op, may\n"
        "    // reduce overhead if this is being called frequently\n"
        "    if (seq > m_seqOrdered.load()) {\n"
        "      // We don't need to lock the queue here, if synchronization\n"
        "      // happens while another thread is submitting then there is\n"
        "      // an inherent race anyway\n"
        "      if (seq == SynchronizeAll)\n"
        "        seq = m_queueOrdered.seqDispatch;\n"
        "\n"
        "      auto t0 = dxvk::high_resolution_clock::now();\n"
        "\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_counterMutex);\n"
        "        m_condOnSync.wait(lock, [this, seq] {\n"
        "          return m_failed.load() || m_seqOrdered.load() >= seq;\n"
        "        });\n"
        "      }\n",
        "dxvk_cs.cpp: unblock synchronize waiter if CS thread fails",
    )

    replace_once(
        root / "src/dxvk/dxvk_cs.cpp",
        "    } catch (const DxvkError& e) {\n"
        "      Logger::err(\"Exception on CS thread!\");\n"
        "      Logger::err(e.message());\n"
        "    }\n"
        "  }\n",
        "    } catch (const DxvkError& e) {\n"
        "      Logger::err(\"Exception on CS thread!\");\n"
        "      Logger::err(e.message());\n"
        "      m_device->markDeviceLost();\n"
        "    } catch (...) {\n"
        "      Logger::err(\"Unknown exception on CS thread!\");\n"
        "      m_device->markDeviceLost();\n"
        "    }\n"
        "\n"
        "    ordered.clear();\n"
        "    highPrio.clear();\n"
        "\n"
        "    if (!m_stopped.load()) {\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "        m_failed.store(true);\n"
        "        m_queueOrdered.queue.clear();\n"
        "        m_queueHighPrio.queue.clear();\n"
        "      }\n"
        "      { std::lock_guard lock(m_counterMutex);\n"
        "        m_seqOrdered.store(~0ull);\n"
        "        m_seqHighPrio.store(~0ull);\n"
        "        m_condOnSync.notify_all();\n"
        "      }\n"
        "    }\n"
        "  }\n",
        "dxvk_cs.cpp: mark device lost and wake sync waiters on CS thread exception",
    )

    # 9. Full video color-space accuracy & HDR10 PQ / HLG -> SDR tone-mapping in
    #    DXVK D3D11VideoContext + d3d11_video_blit_frag.frag:
    #    - Fix Nominal_Range bug (0=UNDEFINED & 1=16-235 are Studio, 2=0-255 is Full)
    #    - Add ITU-R BT.2020 YCbCr matrix & exact 8-bit/10-bit Studio CbCr scaling (255/224, 65535/57344)
    #    - Decode 0xA740-tagged DXGI_COLOR_SPACE_TYPE from Reserved[25:0] (VP20_Set*ColorSpace1)
    #    - Perform ST.2084 PQ / HLG EOTF -> BT.2020-to-BT.709 gamut -> C1 knee HDR->SDR tone-mapping
    #      + sRGB OETF (or linear scRGB G10 output) in d3d11_video_blit_frag.frag.
    replace_once(
        root / "src/d3d11/d3d11_video.h",
        "    struct alignas(16) UboData {\n"
        "      float colorMatrix[3][4];\n"
        "      float coordMatrix[3][2];\n"
        "      VkRect2D srcRect;\n"
        "      float yMin, yMax;\n"
        "      VkBool32 isPlanar;\n"
        "      ExportMode exportMode;\n"
        "    };\n",
        "    struct alignas(16) UboData {\n"
        "      float colorMatrix[3][4];\n"
        "      float coordMatrix[3][2];\n"
        "      VkRect2D srcRect;\n"
        "      float yMin, yMax;\n"
        "      VkBool32 isPlanar;\n"
        "      ExportMode exportMode;\n"
        "      uint32_t transferMode;\n"
        "      uint32_t gamutMode;\n"
        "    };\n",
        "d3d11_video.h: add transferMode and gamutMode to VideoProcessor UboData",
    )

    replace_once(
        root / "src/d3d11/d3d11_video.h",
        "    void ApplyYCbCrMatrix(float pColorMatrix[3][4], bool UseBt709);\n"
        "\n"
        "    void BindOutputView(\n"
        "            Rc<DxvkImageView>               View,\n"
        "            Rc<DxvkImageView>               FirstView);\n"
        "\n"
        "    void BlitStream(\n"
        "      const D3D11VideoProcessorStreamState* pStreamState,\n"
        "      const D3D11_VIDEO_PROCESSOR_STREAM*   pStream);\n",
        "    void ApplyYCbCrMatrix(float pColorMatrix[3][4], uint32_t Matrix, bool StudioRange, bool Is10Bit, bool IsPlanar);\n"
        "\n"
        "    void BindOutputView(\n"
        "            Rc<DxvkImageView>               View,\n"
        "            Rc<DxvkImageView>               FirstView);\n"
        "\n"
        "    void BlitStream(\n"
        "      const D3D11VideoProcessorState*       pOutputState,\n"
        "      const D3D11VideoProcessorStreamState* pStreamState,\n"
        "      const D3D11_VIDEO_PROCESSOR_STREAM*   pStream);\n",
        "d3d11_video.h: extend ApplyYCbCrMatrix & BlitStream for BT.2020/Studio/HDR",
    )

    replace_once(
        root / "src/d3d11/d3d11_video.cpp",
        "        BlitStream(streamState, &pStreams[i]);\n",
        "        BlitStream(videoProcessor->GetState(), streamState, &pStreams[i]);\n",
        "d3d11_video.cpp: pass output color-space state into BlitStream",
    )

    replace_once(
        root / "src/d3d11/d3d11_video.cpp",
        "  void D3D11VideoContext::ApplyYCbCrMatrix(float pColorMatrix[3][4], bool UseBt709) {\n"
        "    static const float pretransform[3][4] = {\n"
        "      { 0.0f, 1.0f, 0.0f,  0.0f },\n"
        "      { 0.0f, 0.0f, 1.0f, -0.5f },\n"
        "      { 1.0f, 0.0f, 0.0f, -0.5f },\n"
        "    };\n"
        "\n"
        "    static const float bt601[3][4] = {\n"
        "      { 1.0f,  0.000000f,  1.402000f, 0.0f },\n"
        "      { 1.0f, -0.344136f, -0.714136f, 0.0f },\n"
        "      { 1.0f,  1.772000f,  0.000000f, 0.0f },\n"
        "    };\n"
        "\n"
        "    static const float bt709[3][4] = {\n"
        "      { 1.0f,  0.000000f,  1.574800f, 0.0f },\n"
        "      { 1.0f, -0.187324f, -0.468124f, 0.0f },\n"
        "      { 1.0f,  1.855600f,  0.000000f, 0.0f },\n"
        "    };\n"
        "\n"
        "    ApplyColorMatrix(pColorMatrix, pretransform);\n"
        "    ApplyColorMatrix(pColorMatrix, UseBt709 ? bt709 : bt601);\n"
        "  }\n",
        "  void D3D11VideoContext::ApplyYCbCrMatrix(float pColorMatrix[3][4], uint32_t Matrix, bool StudioRange, bool Is10Bit, bool IsPlanar) {\n"
        "    const float yMin   = StudioRange ? (Is10Bit ? (4096.0f / 65535.0f) : (16.0f / 255.0f)) : 0.0f;\n"
        "    const float yMax   = StudioRange ? (Is10Bit ? (60160.0f / 65535.0f) : (235.0f / 255.0f))\n"
        "                                     : (Is10Bit ? (65472.0f / 65535.0f) : 1.0f);\n"
        "    const float yScale = IsPlanar ? 1.0f : (1.0f / (yMax - yMin));\n"
        "    const float yOff   = IsPlanar ? 0.0f : (-yMin * yScale);\n"
        "    const float cMid   = Is10Bit ? (32768.0f / 65535.0f) : (128.0f / 255.0f);\n"
        "    const float cScale = StudioRange ? (Is10Bit ? (65535.0f / 57344.0f) : (255.0f / 224.0f))\n"
        "                                     : (Is10Bit ? (65535.0f / 65472.0f) : 1.0f);\n"
        "\n"
        "    const float pretransform[3][4] = {\n"
        "      { 0.0f,   yScale, 0.0f,   yOff          },\n"
        "      { 0.0f,   0.0f,   cScale, -cMid * cScale },\n"
        "      { cScale, 0.0f,   0.0f,   -cMid * cScale },\n"
        "    };\n"
        "\n"
        "    static const float bt601[3][4] = {\n"
        "      { 1.0f,  0.000000f,  1.402000f, 0.0f },\n"
        "      { 1.0f, -0.344136f, -0.714136f, 0.0f },\n"
        "      { 1.0f,  1.772000f,  0.000000f, 0.0f },\n"
        "    };\n"
        "\n"
        "    static const float bt709[3][4] = {\n"
        "      { 1.0f,  0.000000f,  1.574800f, 0.0f },\n"
        "      { 1.0f, -0.187324f, -0.468124f, 0.0f },\n"
        "      { 1.0f,  1.855600f,  0.000000f, 0.0f },\n"
        "    };\n"
        "\n"
        "    static const float bt2020[3][4] = {\n"
        "      { 1.0f,  0.000000f,  1.474600f, 0.0f },\n"
        "      { 1.0f, -0.164553f, -0.571353f, 0.0f },\n"
        "      { 1.0f,  1.881400f,  0.000000f, 0.0f },\n"
        "    };\n"
        "\n"
        "    ApplyColorMatrix(pColorMatrix, pretransform);\n"
        "    ApplyColorMatrix(pColorMatrix, Matrix == 2u ? bt2020 : (Matrix == 1u ? bt709 : bt601));\n"
        "  }\n",
        "d3d11_video.cpp: add BT.2020 matrix and exact 8/10-bit Studio/Full CbCr scaling",
    )

    replace_once(
        root / "src/d3d11/d3d11_video.cpp",
        "  void D3D11VideoContext::BlitStream(\n"
        "    const D3D11VideoProcessorStreamState* pStreamState,\n"
        "    const D3D11_VIDEO_PROCESSOR_STREAM*   pStream) {\n",
        "  void D3D11VideoContext::BlitStream(\n"
        "    const D3D11VideoProcessorState*       pOutputState,\n"
        "    const D3D11VideoProcessorStreamState* pStreamState,\n"
        "    const D3D11_VIDEO_PROCESSOR_STREAM*   pStream) {\n",
        "d3d11_video.cpp: accept pOutputState in BlitStream",
    )

    replace_once(
        root / "src/d3d11/d3d11_video.cpp",
        "    m_ctx->EmitCs([this,\n"
        "      cStreamState  = *pStreamState,\n",
        "    m_ctx->EmitCs([this,\n"
        "      cOutputState  = *pOutputState,\n"
        "      cStreamState  = *pStreamState,\n",
        "d3d11_video.cpp: capture cOutputState in BlitStream CS lambda",
    )

    replace_once(
        root / "src/d3d11/d3d11_video.cpp",
        "      if (cSrcIsYCbCr && !cDstIsYCbCr)\n"
        "        ApplyYCbCrMatrix(uboData.colorMatrix, cStreamState.colorSpace.YCbCr_Matrix);\n"
        "\n"
        "      if (cStreamState.colorSpace.Nominal_Range) {\n"
        "        uboData.yMin = 0.0627451f;\n"
        "        uboData.yMax = 0.9215686f;\n"
        "      }\n",
        "      const bool is10Bit = (cImage->info().format == VK_FORMAT_G10X6_B10X6R10X6_2PLANE_420_UNORM_3PACK16);\n"
        "      const bool hasInCs  = ((cStreamState.colorSpace.Reserved >> 10) == 0xA740u);\n"
        "      const bool hasOutCs = ((cOutputState.outputColorSpace.Reserved >> 10) == 0xA740u);\n"
        "      const uint32_t inCs  = hasInCs  ? (cStreamState.colorSpace.Reserved & 0x3FFu) : 0xFFFFFFFFu;\n"
        "      const uint32_t outCs = hasOutCs ? (cOutputState.outputColorSpace.Reserved & 0x3FFu) : 0x00u;\n"
        "\n"
        "      /* Nominal_Range: 0=UNDEFINED (default Studio for YCbCr), 1=16_235 (Studio), 2=0_255 (Full) */\n"
        "      bool studioRange = cSrcIsYCbCr\n"
        "        ? (cStreamState.colorSpace.Nominal_Range != 2u)\n"
        "        : (cStreamState.colorSpace.RGB_Range != 0u);\n"
        "      uint32_t yuvMatrix = cStreamState.colorSpace.YCbCr_Matrix ? 1u : 0u;\n"
        "      uint32_t inTransfer = 0u;  /* 0=SDR(G22/G24), 1=PQ(G2084), 2=HLG, 3=scRGB(G10) */\n"
        "      bool inBt2020 = false;\n"
        "      if (hasInCs) {\n"
        "        switch (inCs) {\n"
        "          case 0x01u: inTransfer = 3u; studioRange = false; break;\n"
        "          case 0x02u: case 0x14u: studioRange = true; break;\n"
        "          case 0x03u: case 0x15u: studioRange = true; inBt2020 = true; break;\n"
        "          case 0x05u: case 0x07u: studioRange = false; yuvMatrix = 0u; break;\n"
        "          case 0x06u: studioRange = true; yuvMatrix = 0u; break;\n"
        "          case 0x08u: case 0x16u: studioRange = true; yuvMatrix = 1u; break;\n"
        "          case 0x09u: studioRange = false; yuvMatrix = 1u; break;\n"
        "          case 0x0au: case 0x0fu: case 0x17u: case 0x18u:\n"
        "            studioRange = true; yuvMatrix = 2u; inBt2020 = true; break;\n"
        "          case 0x0bu:\n"
        "            studioRange = false; yuvMatrix = 2u; inBt2020 = true; break;\n"
        "          case 0x0cu:\n"
        "            studioRange = false; inTransfer = 1u; inBt2020 = true; break;\n"
        "          case 0x0du: case 0x10u:\n"
        "            studioRange = true; yuvMatrix = 2u; inTransfer = 1u; inBt2020 = true; break;\n"
        "          case 0x0eu:\n"
        "            studioRange = true; inTransfer = 1u; inBt2020 = true; break;\n"
        "          case 0x11u:\n"
        "            studioRange = false; inBt2020 = true; break;\n"
        "          case 0x12u:\n"
        "            studioRange = true; yuvMatrix = 2u; inTransfer = 2u; inBt2020 = true; break;\n"
        "          case 0x13u:\n"
        "            studioRange = false; yuvMatrix = 2u; inTransfer = 2u; inBt2020 = true; break;\n"
        "          default: break;\n"
        "        }\n"
        "      }\n"
        "\n"
        "      uint32_t outTransfer = 0u; /* 0=SDR(G22/G24), 1=PQ(G2084), 2=HLG, 3=scRGB(G10) */\n"
        "      bool outBt2020 = false;\n"
        "      bool outStudioRgb = (!hasOutCs) ? (cOutputState.outputColorSpace.RGB_Range != 0u) : false;\n"
        "      if (hasOutCs) {\n"
        "        switch (outCs) {\n"
        "          case 0x01u: outTransfer = 3u; break;\n"
        "          case 0x02u: case 0x14u: outStudioRgb = true; break;\n"
        "          case 0x03u: case 0x15u: outStudioRgb = true; outBt2020 = true; break;\n"
        "          case 0x0au: case 0x0bu: case 0x0fu: case 0x11u: case 0x17u: case 0x18u:\n"
        "            outBt2020 = true; break;\n"
        "          case 0x0cu: case 0x0du: case 0x10u:\n"
        "            outTransfer = 1u; outBt2020 = true; break;\n"
        "          case 0x0eu:\n"
        "            outTransfer = 1u; outBt2020 = true; outStudioRgb = true; break;\n"
        "          case 0x12u: case 0x13u:\n"
        "            outTransfer = 2u; outBt2020 = true; break;\n"
        "          default: break;\n"
        "        }\n"
        "      }\n"
        "\n"
        "      if (cSrcIsYCbCr && !cDstIsYCbCr) {\n"
        "        ApplyYCbCrMatrix(uboData.colorMatrix, yuvMatrix, studioRange, is10Bit, uboData.isPlanar);\n"
        "        if (studioRange) {\n"
        "          uboData.yMin = is10Bit ? (4096.0f / 65535.0f) : (16.0f / 255.0f);\n"
        "          uboData.yMax = is10Bit ? (60160.0f / 65535.0f) : (235.0f / 255.0f);\n"
        "        } else if (is10Bit) {\n"
        "          uboData.yMin = 0.0f;\n"
        "          uboData.yMax = 65472.0f / 65535.0f;\n"
        "        }\n"
        "      } else if (!cSrcIsYCbCr && !cDstIsYCbCr && studioRange && !outStudioRgb) {\n"
        "        const float s = 255.0f / 219.0f;\n"
        "        const float o = -16.0f / 219.0f;\n"
        "        const float rgbExpand[3][4] = {\n"
        "          { s, 0.0f, 0.0f, o },\n"
        "          { 0.0f, s, 0.0f, o },\n"
        "          { 0.0f, 0.0f, s, o },\n"
        "        };\n"
        "        ApplyColorMatrix(uboData.colorMatrix, rgbExpand);\n"
        "      }\n"
        "\n"
        "      uboData.transferMode = 0u;\n"
        "      uboData.gamutMode    = 0u;\n"
        "      if (!cDstIsYCbCr) {\n"
        "        if (inBt2020 && !outBt2020)\n"
        "          uboData.gamutMode = 1u;\n"
        "        if (inTransfer == 1u && outTransfer == 0u)\n"
        "          uboData.transferMode = 1u;       /* PQ -> SDR */\n"
        "        else if (inTransfer == 2u && outTransfer == 0u)\n"
        "          uboData.transferMode = 2u;       /* HLG -> SDR */\n"
        "        else if (inTransfer == 1u && outTransfer == 3u)\n"
        "          uboData.transferMode = 3u;       /* PQ -> linear scRGB */\n"
        "        else if (inTransfer == 2u && outTransfer == 3u)\n"
        "          uboData.transferMode = 4u;       /* HLG -> linear scRGB */\n"
        "        else if (inTransfer == 0u && outTransfer == 3u)\n"
        "          uboData.transferMode = 5u;       /* SDR -> linear scRGB */\n"
        "        else if (inTransfer == 0u && outTransfer == 0u && uboData.gamutMode != 0u)\n"
        "          uboData.transferMode = 6u;       /* BT.2020 SDR -> BT.709 SDR */\n"
        "      }\n",
        "d3d11_video.cpp: decode DXGI_COLOR_SPACE_TYPE and drive Studio/Full + HDR/BT.2020 conversion",
    )

    replace_once(
        root / "src/d3d11/shaders/d3d11_video_blit_frag.frag",
        "#define EXPORT_RGBA (0u)\n"
        "#define EXPORT_Y (1u)\n"
        "#define EXPORT_CbCr (2u)\n",
        "#define EXPORT_RGBA (0u)\n"
        "#define EXPORT_Y (1u)\n"
        "#define EXPORT_CbCr (2u)\n"
        "\n"
        "#define TRANSFER_NONE           (0u)\n"
        "#define TRANSFER_PQ_TO_SDR      (1u)\n"
        "#define TRANSFER_HLG_TO_SDR     (2u)\n"
        "#define TRANSFER_PQ_TO_SCRGB    (3u)\n"
        "#define TRANSFER_HLG_TO_SCRGB   (4u)\n"
        "#define TRANSFER_SDR_TO_SCRGB   (5u)\n"
        "#define TRANSFER_SDR_GAMUT_ONLY (6u)\n"
        "\n"
        "#define GAMUT_NONE              (0u)\n"
        "#define GAMUT_2020_TO_709       (1u)\n",
        "d3d11_video_blit_frag.frag: define HDR/BT.2020 transfer & gamut modes",
    )

    replace_once(
        root / "src/d3d11/shaders/d3d11_video_blit_frag.frag",
        "  bool is_planar;\n"
        "  uint export_mode;\n"
        "};\n",
        "  bool is_planar;\n"
        "  uint export_mode;\n"
        "  uint transfer_mode;\n"
        "  uint gamut_mode;\n"
        "};\n",
        "d3d11_video_blit_frag.frag: add transfer_mode & gamut_mode UBO fields",
    )

    replace_once(
        root / "src/d3d11/shaders/d3d11_video_blit_frag.frag",
        "void main() {\n",
        "vec3 pq_eotf_nits(vec3 v) {\n"
        "  v = clamp(v, 0.0f, 1.0f);\n"
        "  const float m1 = 2610.0f / 16384.0f;\n"
        "  const float m2 = 2523.0f / 32.0f;\n"
        "  const float c1 = 3424.0f / 4096.0f;\n"
        "  const float c2 = 2413.0f / 128.0f;\n"
        "  const float c3 = 2392.0f / 128.0f;\n"
        "  vec3 np = pow(v, vec3(1.0f / m2));\n"
        "  vec3 num = max(np - c1, vec3(0.0f));\n"
        "  vec3 den = max(c2 - c3 * np, vec3(1e-6f));\n"
        "  return 10000.0f * pow(num / den, vec3(1.0f / m1));\n"
        "}\n"
        "\n"
        "vec3 hlg_eotf_nits(vec3 v) {\n"
        "  v = clamp(v, 0.0f, 1.0f);\n"
        "  const float a = 0.17883277f;\n"
        "  const float b = 0.28466892f;\n"
        "  const float c = 0.55991073f;\n"
        "  vec3 lo = (v * v) * (1.0f / 3.0f);\n"
        "  vec3 hi = (exp((v - c) / a) + b) * (1.0f / 12.0f);\n"
        "  vec3 scene = mix(lo, hi, greaterThan(v, vec3(0.5f)));\n"
        "  float ys = dot(scene, vec3(0.2627f, 0.6780f, 0.0593f));\n"
        "  return 1000.0f * scene * pow(max(ys, 1e-6f), 0.2f);\n"
        "}\n"
        "\n"
        "vec3 bt2020_to_bt709(vec3 c) {\n"
        "  return vec3(\n"
        "     1.660491f * c.r - 0.587641f * c.g - 0.072850f * c.b,\n"
        "    -0.124550f * c.r + 1.132900f * c.g - 0.008349f * c.b,\n"
        "    -0.018151f * c.r - 0.100579f * c.g + 1.118730f * c.b\n"
        "  );\n"
        "}\n"
        "\n"
        "vec3 tonemap_hdr_to_sdr(vec3 lin) {\n"
        "  lin = max(lin, vec3(0.0f));\n"
        "  float peak = max(max(lin.r, lin.g), lin.b);\n"
        "  const float knee = 0.75f;\n"
        "  if (peak > knee) {\n"
        "    float d = peak - knee;\n"
        "    float head = 1.0f - knee;\n"
        "    float mapped = knee + head * (d / (head + d));\n"
        "    lin *= (mapped / peak);\n"
        "  }\n"
        "  return clamp(lin, 0.0f, 1.0f);\n"
        "}\n"
        "\n"
        "vec3 srgb_oetf(vec3 c) {\n"
        "  c = clamp(c, 0.0f, 1.0f);\n"
        "  vec3 lo = c * 12.92f;\n"
        "  vec3 hi = 1.055f * pow(c, vec3(1.0f / 2.4f)) - 0.055f;\n"
        "  return mix(lo, hi, greaterThan(c, vec3(0.0031308f)));\n"
        "}\n"
        "\n"
        "void main() {\n",
        "d3d11_video_blit_frag.frag: add PQ/HLG EOTF, BT.2020->BT.709 gamut, tone-mapping, and sRGB OETF",
    )

    replace_once(
        root / "src/d3d11/shaders/d3d11_video_blit_frag.frag",
        "  if (export_mode == EXPORT_RGBA)\n"
        "    o_color = accum;\n",
        "  if (export_mode == EXPORT_RGBA && transfer_mode != TRANSFER_NONE) {\n"
        "    vec3 lin = accum.rgb;\n"
        "    if (transfer_mode == TRANSFER_PQ_TO_SDR) {\n"
        "      lin = pq_eotf_nits(lin) * (1.0f / 203.0f);\n"
        "    } else if (transfer_mode == TRANSFER_HLG_TO_SDR) {\n"
        "      lin = hlg_eotf_nits(lin) * (1.0f / 203.0f);\n"
        "    } else if (transfer_mode == TRANSFER_PQ_TO_SCRGB) {\n"
        "      lin = pq_eotf_nits(lin) * (1.0f / 80.0f);\n"
        "    } else if (transfer_mode == TRANSFER_HLG_TO_SCRGB) {\n"
        "      lin = hlg_eotf_nits(lin) * (1.0f / 80.0f);\n"
        "    } else {\n"
        "      lin = pow(clamp(lin, 0.0f, 1.0f), vec3(2.2f));\n"
        "    }\n"
        "\n"
        "    if (gamut_mode == GAMUT_2020_TO_709)\n"
        "      lin = bt2020_to_bt709(lin);\n"
        "\n"
        "    if (transfer_mode == TRANSFER_PQ_TO_SDR || transfer_mode == TRANSFER_HLG_TO_SDR)\n"
        "      accum.rgb = srgb_oetf(tonemap_hdr_to_sdr(lin));\n"
        "    else if (transfer_mode == TRANSFER_SDR_GAMUT_ONLY)\n"
        "      accum.rgb = srgb_oetf(lin);\n"
        "    else\n"
        "      accum.rgb = lin;\n"
        "  }\n"
        "\n"
        "  if (export_mode == EXPORT_RGBA)\n"
        "    o_color = accum;\n",
        "d3d11_video_blit_frag.frag: execute PQ/HLG/BT.2020 tone-mapping & color-space conversion",
    )

    # 10. UMA multi-process memory allocator right-sizing, zero-polling one-shot idle trim,
    #     and real IDXGIDevice3::Trim() / DxvkDevice::trimMemory() implementation.
    #     On 8 GB UMA Windows desktops (15-25 concurrent D3D11 processes: DWM, Explorer, Edge,
    #     WinUI, Steam, etc.), upstream DXVK's discrete-GPU 256 MiB maxChunkSize, HVV 256 MiB
    #     override, 256 MiB per-pool unused-chunk retention, and submission-only timed cleanup
    #     pinned 2.2-2.8 GB of non-paged kernel RAM (mostly 128-256 MiB chunks) and caused
    #     heavy OS paging & window-open frame drops.
    replace_once(
        root / "src/dxvk/dxvk_memory.h",
        "    void cleanupUnusedFromLockedAllocator(\n"
        "            high_resolution_clock::time_point time);\n",
        "    void cleanupUnusedFromLockedAllocator(\n"
        "            high_resolution_clock::time_point time);\n"
        "\n"
        "    void cleanupAllFromLockedAllocator();\n"
        "\n"
        "    bool hasCachedAllocations();\n",
        "dxvk_memory.h: declare cleanupAllFromLockedAllocator and hasCachedAllocations",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.h",
        "    auto pollRelocationList(uint32_t count, VkDeviceSize size) {\n"
        "      return m_relocations.poll(count, size);\n"
        "    }\n",
        "    auto pollRelocationList(uint32_t count, VkDeviceSize size) {\n"
        "      return m_relocations.poll(count, size);\n"
        "    }\n"
        "\n"
        "    void trim();\n"
        "\n"
        "    bool hasIdleCleanupPending();\n",
        "dxvk_memory.h: declare DxvkMemoryAllocator::trim and hasIdleCleanupPending",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "        m_cacheSize -= PoolCapacityInBytes;\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "  DxvkRelocationList::DxvkRelocationList() {\n",
        "        m_cacheSize -= PoolCapacityInBytes;\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "\n"
        "\n"
        "  void DxvkSharedAllocationCache::cleanupAllFromLockedAllocator() {\n"
        "    for (auto& freeList : m_freeLists) {\n"
        "      DxvkResourceAllocation* head = nullptr;\n"
        "      { std::unique_lock freeLock(m_freeMutex);\n"
        "        head = std::exchange(freeList.head, nullptr);\n"
        "        freeList.size = 0u;\n"
        "      }\n"
        "      if (head)\n"
        "        m_allocator->freeCachedAllocationsLocked(head);\n"
        "    }\n"
        "\n"
        "    std::unique_lock poolLock(m_poolMutex);\n"
        "\n"
        "    for (auto& pool : m_pools) {\n"
        "      while (pool.listIndex >= 0) {\n"
        "        int32_t listIndex = pool.listIndex;\n"
        "        m_allocator->freeCachedAllocationsLocked(m_lists[listIndex].head);\n"
        "\n"
        "        pool.listIndex = m_lists[listIndex].next;\n"
        "        pool.listCount -= 1u;\n"
        "\n"
        "        m_lists[listIndex].head = nullptr;\n"
        "        m_lists[listIndex].next = m_nextList;\n"
        "        m_nextList = listIndex;\n"
        "\n"
        "        if (m_cacheSize >= PoolCapacityInBytes)\n"
        "          m_cacheSize -= PoolCapacityInBytes;\n"
        "        else\n"
        "          m_cacheSize = 0u;\n"
        "      }\n"
        "      pool.drainTime = high_resolution_clock::time_point();\n"
        "    }\n"
        "  }\n"
        "\n"
        "\n"
        "  bool DxvkSharedAllocationCache::hasCachedAllocations() {\n"
        "    { std::unique_lock freeLock(m_freeMutex);\n"
        "      for (const auto& freeList : m_freeLists) {\n"
        "        if (freeList.head)\n"
        "          return true;\n"
        "      }\n"
        "    }\n"
        "    { std::unique_lock poolLock(m_poolMutex);\n"
        "      return m_cacheSize > 0u;\n"
        "    }\n"
        "  }\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "  DxvkRelocationList::DxvkRelocationList() {\n",
        "dxvk_memory.cpp: implement DxvkSharedAllocationCache::cleanupAllFromLockedAllocator and hasCachedAllocations",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "      type.devicePool.maxChunkSize = determineMaxChunkSize(type, false);\n"
        "      type.mappedPool.maxChunkSize = determineMaxChunkSize(type, true);\n"
        "\n"
        "      // Uncached system memory is going to be used for large temporary allocations\n"
        "      // during resource creation. Account for that by always using full-sized chunks.\n"
        "      if ((type.properties.propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT)\n"
        "       && !(type.properties.propertyFlags & (VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT)))\n"
        "        type.mappedPool.nextChunkSize = type.mappedPool.maxChunkSize;\n",
        "      type.devicePool.maxChunkSize = determineMaxChunkSize(type, false);\n"
        "      type.mappedPool.maxChunkSize = determineMaxChunkSize(type, true);\n"
        "\n"
        "      if (m_device->isUnifiedMemoryArchitecture()) {\n"
        "        constexpr VkDeviceSize UmaMinChunkSize = 2ull << 20;\n"
        "        type.devicePool.nextChunkSize = std::min(UmaMinChunkSize, type.devicePool.maxChunkSize);\n"
        "        type.mappedPool.nextChunkSize = std::min(UmaMinChunkSize, type.mappedPool.maxChunkSize);\n"
        "      } else if ((type.properties.propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT)\n"
        "       && !(type.properties.propertyFlags & (VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT))) {\n"
        "        // Uncached system memory is going to be used for large temporary allocations\n"
        "        // during resource creation. Account for that by always using full-sized chunks.\n"
        "        type.mappedPool.nextChunkSize = type.mappedPool.maxChunkSize;\n"
        "      }\n",
        "dxvk_memory.cpp: initialize UMA pools with 2 MiB starting chunk size",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "      if (allocationInfo.properties & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) {\n"
        "        if (allocationInfo.properties & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) {\n",
        "      if (allocationInfo.properties & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) {\n"
        "        if (!m_device->isUnifiedMemoryArchitecture()\n"
        "         && (allocationInfo.properties & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) {\n",
        "dxvk_memory.cpp: disable discrete-GPU 256 MiB HVV chunk size override on UMA",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "      VkDeviceSize desiredSize = selectedPool.nextChunkSize;\n"
        "\n"
        "      while (desiredSize < size * minResourcesPerChunk)\n"
        "        desiredSize *= 2u;\n",
        "      VkDeviceSize desiredSize = selectedPool.nextChunkSize;\n"
        "\n"
        "      while (desiredSize < size * minResourcesPerChunk && desiredSize < maxChunkSize)\n"
        "        desiredSize *= 2u;\n"
        "\n"
        "      desiredSize = std::min(desiredSize, maxChunkSize);\n",
        "dxvk_memory.cpp: clamp desiredSize to maxChunkSize in allocateMemory",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "    while (!chunk.memory && desiredSize >= std::max(requiredSize, DxvkMemoryPool::MinChunkSize)) {\n"
        "      chunk = allocateDeviceMemory(type, desiredSize, nullptr);\n"
        "      desiredSize /= 2u;\n"
        "    }\n",
        "    VkDeviceSize minChunkSize = m_device->isUnifiedMemoryArchitecture()\n"
        "      ? (2ull << 20)\n"
        "      : DxvkMemoryPool::MinChunkSize;\n"
        "\n"
        "    while (!chunk.memory && desiredSize >= std::max(requiredSize, minChunkSize)) {\n"
        "      chunk = allocateDeviceMemory(type, desiredSize, nullptr);\n"
        "      desiredSize /= 2u;\n"
        "    }\n",
        "dxvk_memory.cpp: allow 2 MiB minimum chunk fallback on UMA in allocateChunkInPool",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "    VkDeviceSize maxUnusedMemory = pool.maxChunkSize;\n"
        "\n"
        "    if (&pool == &type.mappedPool)\n"
        "      maxUnusedMemory *= 4u;\n"
        "\n"
        "    // Factor current memory allocation into the decision to free chunks\n"
        "    VkDeviceSize heapBudget = type.heap->memoryBudget;\n"
        "    VkDeviceSize heapAllocated = getMemoryStats(type.heap->index).memoryAllocated;\n",
        "    bool isUma = m_device->isUnifiedMemoryArchitecture();\n"
        "    VkDeviceSize maxUnusedMemory = pool.maxChunkSize;\n"
        "\n"
        "    if (!isUma && &pool == &type.mappedPool)\n"
        "      maxUnusedMemory *= 4u;\n"
        "\n"
        "    // Factor current memory allocation into the decision to free chunks\n"
        "    VkDeviceSize heapBudget = type.heap->memoryBudget;\n"
        "    VkDeviceSize heapAllocated = getMemoryStats(type.heap->index).memoryAllocated;\n"
        "\n"
        "    if (isUma && m_device->features().extMemoryBudget && heapBudget > 0u &&\n"
        "        heapAllocated >= heapBudget) {\n"
        "      // Only drop idle chunk retention when actually at/over VK_EXT_memory_budget\n"
        "      // (matching upstream DXVK over-budget semantics without premature thrashing).\n"
        "      maxUnusedMemory = 0u;\n"
        "    }\n",
        "dxvk_memory.cpp: keep 1 working empty chunk within VK_EXT_memory_budget and drop to 0 only when over budget",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "      // Free chunks that have not been used in some time, but only free\n"
        "      // one chunk per iteration. Reset the timer if we already freed one.\n"
        "      if (!shouldFree && time != high_resolution_clock::time_point()) {\n"
        "        if (chunk.unusedTime == high_resolution_clock::time_point() || chunkFreed)\n"
        "          chunk.unusedTime = time;\n"
        "        else\n"
        "          shouldFree = time - chunk.unusedTime >= std::chrono::seconds(20);\n"
        "      }\n"
        "\n"
        "      if (shouldFree) {\n"
        "        freeDeviceMemory(type, chunk.memory);\n"
        "        heapAllocated -= chunk.memory.size;\n"
        "\n"
        "        chunk = DxvkMemoryChunk();\n"
        "        pool.pageAllocator.removeChunk(i);\n"
        "\n"
        "        chunkFreed = true;\n"
        "      }\n"
        "    }\n"
        "\n"
        "    return chunkFreed;\n",
        "      // Free chunks that have not been used in some time.\n"
        "      if (!shouldFree && time != high_resolution_clock::time_point()) {\n"
        "        auto idleLimit = isUma ? std::chrono::seconds(5) : std::chrono::seconds(20);\n"
        "        if (chunk.unusedTime == high_resolution_clock::time_point() || (!isUma && chunkFreed))\n"
        "          chunk.unusedTime = time;\n"
        "        else\n"
        "          shouldFree = time - chunk.unusedTime >= idleLimit;\n"
        "      }\n"
        "\n"
        "      if (shouldFree) {\n"
        "        freeDeviceMemory(type, chunk.memory);\n"
        "        heapAllocated -= chunk.memory.size;\n"
        "\n"
        "        chunk = DxvkMemoryChunk();\n"
        "        pool.pageAllocator.removeChunk(i);\n"
        "\n"
        "        chunkFreed = true;\n"
        "      }\n"
        "    }\n"
        "\n"
        "    if (chunkFreed && isUma) {\n"
        "      constexpr VkDeviceSize UmaMinChunkSize = 2ull << 20;\n"
        "      while (pool.nextChunkSize > UmaMinChunkSize && pool.nextChunkSize > type.stats.memoryAllocated / 2u)\n"
        "        pool.nextChunkSize /= 2u;\n"
        "    }\n"
        "\n"
        "    return chunkFreed;\n",
        "dxvk_memory.cpp: use 5s idle expiry and shrink nextChunkSize on UMA",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "    // Always use at least the minimum chunk size\n"
        "    return std::max(size, DxvkMemoryPool::MinChunkSize);\n"
        "  }\n",
        "    if (m_device->isUnifiedMemoryArchitecture()) {\n"
        "      // Multi-process Windows UMA desktops run 15-25 concurrent D3D11 devices.\n"
        "      // Cap chunk size to 32 MiB device / 16 MiB mapped (8x/4x smaller than\n"
        "      // discrete-GPU defaults) so 16-25 MiB 3K render targets and D2D atlases\n"
        "      // become dedicated exact-size allocations without pinning 128-256 MiB\n"
        "      // chunks, while 4-8 MiB browser/Skia/game surfaces still suballocate\n"
        "      // cleanly with zero per-frame vkAllocateMemory/vkFreeMemory thrashing.\n"
        "      VkDeviceSize umaCap = mappable ? (16ull << 20) : (32ull << 20);\n"
        "      size = std::min(size, umaCap);\n"
        "      return std::max<VkDeviceSize>(size, 2ull << 20);\n"
        "    }\n"
        "\n"
        "    // Always use at least the minimum chunk size\n"
        "    return std::max(size, DxvkMemoryPool::MinChunkSize);\n"
        "  }\n",
        "dxvk_memory.cpp: cap UMA maxChunkSize to 32 MiB device / 16 MiB mapped",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "  void DxvkMemoryAllocator::performTimedTasksLocked(high_resolution_clock::time_point currentTime) {\n"
        "    // Re-query current memory budgets\n"
        "    updateMemoryHeapBudgets();\n"
        "\n"
        "    // Periodically free unused memory chunks and update\n"
        "    // memory allocation statistics for the adapter.\n"
        "    for (uint32_t i = 0; i < m_memHeapCount; i++)\n"
        "      freeEmptyChunksInHeap(m_memHeaps[i], 0, currentTime);\n"
        "\n"
        "    // Periodically clean up unused cached allocations\n"
        "    for (uint32_t i = 0; i < m_memTypeCount; i++) {\n"
        "      if (m_memTypes[i].sharedCache)\n"
        "        m_memTypes[i].sharedCache->cleanupUnusedFromLockedAllocator(currentTime);\n"
        "    }\n",
        "  void DxvkMemoryAllocator::performTimedTasksLocked(high_resolution_clock::time_point currentTime) {\n"
        "    // Re-query current memory budgets\n"
        "    updateMemoryHeapBudgets();\n"
        "\n"
        "    bool umaOverBudget = false;\n"
        "    if (m_device->isUnifiedMemoryArchitecture() && m_device->features().extMemoryBudget) {\n"
        "      for (uint32_t i = 0; i < m_memHeapCount; i++) {\n"
        "        VkDeviceSize hb = m_memHeaps[i].memoryBudget;\n"
        "        if (hb > 0u && getMemoryStats(i).memoryAllocated >= hb) {\n"
        "          umaOverBudget = true;\n"
        "          break;\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "\n"
        "    // Only flush cached suballocations early when actually over VK_EXT_memory_budget.\n"
        "    if (umaOverBudget) {\n"
        "      for (uint32_t i = 0; i < m_memTypeCount; i++) {\n"
        "        if (m_memTypes[i].sharedCache)\n"
        "          m_memTypes[i].sharedCache->cleanupAllFromLockedAllocator();\n"
        "      }\n"
        "    }\n"
        "\n"
        "    // Periodically free unused memory chunks and update\n"
        "    // memory allocation statistics for the adapter.\n"
        "    for (uint32_t i = 0; i < m_memHeapCount; i++)\n"
        "      freeEmptyChunksInHeap(m_memHeaps[i], 0, currentTime);\n"
        "\n"
        "    // Periodically clean up unused cached allocations\n"
        "    if (!umaOverBudget) {\n"
        "      for (uint32_t i = 0; i < m_memTypeCount; i++) {\n"
        "        if (m_memTypes[i].sharedCache)\n"
        "          m_memTypes[i].sharedCache->cleanupUnusedFromLockedAllocator(currentTime);\n"
        "      }\n"
        "    }\n",
        "dxvk_memory.cpp: flush sharedCache before freeing empty chunks only when over VK_EXT_memory_budget",
    )

    replace_once(
        root / "src/dxvk/dxvk_memory.cpp",
        "    std::unique_lock lock(m_mutex);\n"
        "    performTimedTasksLocked(currentTime);\n"
        "  }\n",
        "    std::unique_lock lock(m_mutex);\n"
        "    performTimedTasksLocked(currentTime);\n"
        "  }\n"
        "\n"
        "\n"
        "  void DxvkMemoryAllocator::trim() {\n"
        "    std::unique_lock lock(m_mutex);\n"
        "\n"
        "    for (uint32_t i = 0; i < m_memTypeCount; i++) {\n"
        "      if (m_memTypes[i].sharedCache)\n"
        "        m_memTypes[i].sharedCache->cleanupAllFromLockedAllocator();\n"
        "    }\n"
        "\n"
        "    for (uint32_t i = 0; i < m_memHeapCount; i++)\n"
        "      freeEmptyChunksInHeap(m_memHeaps[i], VkDeviceSize(-1), high_resolution_clock::time_point());\n"
        "  }\n"
        "\n"
        "\n"
        "  bool DxvkMemoryAllocator::hasIdleCleanupPending() {\n"
        "    std::unique_lock lock(m_mutex);\n"
        "\n"
        "    for (uint32_t i = 0; i < m_memTypeCount; i++) {\n"
        "      auto& type = m_memTypes[i];\n"
        "\n"
        "      if (type.sharedCache && type.sharedCache->hasCachedAllocations())\n"
        "        return true;\n"
        "\n"
        "      for (uint32_t j = 0; j < type.devicePool.chunks.size(); j++) {\n"
        "        if (type.devicePool.chunks[j].memory.memory && !type.devicePool.pageAllocator.pagesUsed(j))\n"
        "          return true;\n"
        "      }\n"
        "\n"
        "      for (uint32_t j = 0; j < type.mappedPool.chunks.size(); j++) {\n"
        "        if (type.mappedPool.chunks[j].memory.memory && !type.mappedPool.pageAllocator.pagesUsed(j))\n"
        "          return true;\n"
        "      }\n"
        "    }\n"
        "\n"
        "    return false;\n"
        "  }\n",
        "dxvk_memory.cpp: implement DxvkMemoryAllocator::trim and hasIdleCleanupPending",
    )

    replace_once(
        root / "src/dxvk/dxvk_device.h",
        "    void markDeviceLost() {\n"
        "      m_submissionQueue.markDeviceLost();\n"
        "    }\n",
        "    void markDeviceLost() {\n"
        "      m_submissionQueue.markDeviceLost();\n"
        "    }\n"
        "\n"
        "    void trimMemory() {\n"
        "      m_objects.memoryManager().trim();\n"
        "    }\n",
        "dxvk_device.h: expose DxvkDevice::trimMemory()",
    )

    replace_once(
        root / "src/dxvk/dxvk_queue.cpp",
        "  void DxvkSubmissionQueue::submitCmdLists() {\n"
        "    env::setThreadName(\"dxvk-submit\");\n"
        "\n"
        "    while (!m_stopped.load()) {\n"
        "      DxvkSubmitEntry entry;\n"
        "\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "\n"
        "        m_appendCond.wait(lock, [this] {\n"
        "          return m_stopped.load() || !m_submitQueue.empty();\n"
        "        });\n"
        "\n"
        "        if (m_stopped.load())\n"
        "          return;\n"
        "\n"
        "        entry = std::move(m_submitQueue.front());\n"
        "      }\n",
        "  void DxvkSubmissionQueue::submitCmdLists() {\n"
        "    env::setThreadName(\"dxvk-submit\");\n"
        "    const bool isUma = m_device->isUnifiedMemoryArchitecture();\n"
        "    bool trimmedIdle = false;\n"
        "\n"
        "    while (!m_stopped.load()) {\n"
        "      DxvkSubmitEntry entry;\n"
        "\n"
        "      { std::unique_lock<dxvk::mutex> lock(m_mutex);\n"
        "\n"
        "        if (isUma && !trimmedIdle && m_submitQueue.empty() && !m_stopped.load()) {\n"
        "          if (!m_appendCond.wait_for(lock, std::chrono::seconds(5), [this] {\n"
        "            return m_stopped.load() || !m_submitQueue.empty();\n"
        "          })) {\n"
        "            lock.unlock();\n"
        "            auto& mm = m_device->m_objects.memoryManager();\n"
        "            if (mm.hasIdleCleanupPending())\n"
        "              mm.trim();\n"
        "            trimmedIdle = true;\n"
        "            continue;\n"
        "          }\n"
        "        } else {\n"
        "          m_appendCond.wait(lock, [this] {\n"
        "            return m_stopped.load() || !m_submitQueue.empty();\n"
        "          });\n"
        "        }\n"
        "\n"
        "        if (m_stopped.load())\n"
        "          return;\n"
        "\n"
        "        entry = std::move(m_submitQueue.front());\n"
        "        trimmedIdle = false;\n"
        "      }\n",
        "dxvk_queue.cpp: add zero-polling one-shot 5s idle trim off the active submission hot path",
    )

    replace_once(
        root / "src/d3d11/d3d11_initializer.h",
        "    // Maximum amount of staging memory to allocate before flushing\n"
        "    constexpr static size_t MaxMemoryPerSubmission = (env::is32BitHostPlatform() ? 12u : 48u) << 20;\n"
        "\n"
        "    // Maximum amount of memory in flight. If there are pending uploads while\n"
        "    // this limit is exceeded, further initialization will be stalled.\n"
        "    constexpr static size_t MaxMemoryInFlight = 4u * MaxMemoryPerSubmission;\n",
        "    // Maximum amount of staging memory to allocate before flushing.\n"
        "    // On 3K (3048x2032) displays a single RGBA8 surface is 23.63 MiB; keeping\n"
        "    // 32-bit x86 at 12 MiB forced mid-frame stalls on every 3K texture upload.\n"
        "    // Raise x86 to 28 MiB / 64 MiB in-flight (safe for 32-bit VA space).\n"
        "    constexpr static size_t MaxMemoryPerSubmission = (env::is32BitHostPlatform() ? 28u : 48u) << 20;\n"
        "\n"
        "    // Maximum amount of memory in flight. If there are pending uploads while\n"
        "    // this limit is exceeded, further initialization will be stalled.\n"
        "    constexpr static size_t MaxMemoryInFlight = (env::is32BitHostPlatform() ? 64u : 192u) << 20;\n",
        "d3d11_initializer.h: avoid x86 12 MiB 3K texture upload cliff (28 MiB submit / 64 MiB in-flight)",
    )

    replace_once(
        root / "src/d3d11/d3d11_device.cpp",
        "  void STDMETHODCALLTYPE D3D11DXGIDevice::Trim() {\n"
        "    static bool s_errorShown = false;\n"
        "\n"
        "    if (!std::exchange(s_errorShown, true))\n"
        "      Logger::warn(\"D3D11DXGIDevice::Trim: Stub\");\n"
        "  }\n",
        "  void STDMETHODCALLTYPE D3D11DXGIDevice::Trim() {\n"
        "    if (m_dxvkDevice != nullptr)\n"
        "      m_dxvkDevice->trimMemory();\n"
        "  }\n",
        "d3d11_device.cpp: wire D3D11DXGIDevice::Trim() to DxvkDevice::trimMemory()",
    )

    # 11. Default dxvk.enableGraphicsPipelineLibrary off on Mesa Turnip while
    #     preserving explicit DXVK_CONFIG="dxvk.enableGraphicsPipelineLibrary=True"
    #     override. Fast-linked GPL pipelines on Adreno 740 / Turnip 27.0 trigger
    #     deterministic 3D RBBM_HANG_DETECT hangs (HLSQ/VPC/LRZ/RB/RAS/TSE busy,
    #     SP_BUSY=0) in Unity D3D11 workloads; disabling GPL restores full stability
    #     with UBWC, MSAA, LRZ, HW binning, and shader caches enabled.
    replace_once(
        root / "src/dxvk/dxvk_device.cpp",
        "  bool DxvkDevice::canUseGraphicsPipelineLibrary() const {\n"
        "    // Without graphicsPipelineLibraryIndependentInterpolationDecoration, we\n"
        "    // cannot use this effectively in many games since no client API provides\n"
        "    // interpoation qualifiers in vertex shaders.\n"
        "    return m_features.extGraphicsPipelineLibrary.graphicsPipelineLibrary\n"
        "        && m_properties.extGraphicsPipelineLibrary.graphicsPipelineLibraryIndependentInterpolationDecoration\n"
        "        && m_options.enableGraphicsPipelineLibrary != Tristate::False;\n"
        "  }\n",
        "  bool DxvkDevice::canUseGraphicsPipelineLibrary() const {\n"
        "    // Without graphicsPipelineLibraryIndependentInterpolationDecoration, we\n"
        "    // cannot use this effectively in many games since no client API provides\n"
        "    // interpoation qualifiers in vertex shaders.\n"
        "    bool enableGpl = !m_adapter->matchesDriver(VK_DRIVER_ID_MESA_TURNIP);\n"
        "    applyTristate(enableGpl, m_options.enableGraphicsPipelineLibrary);\n"
        "\n"
        "    return m_features.extGraphicsPipelineLibrary.graphicsPipelineLibrary\n"
        "        && m_properties.extGraphicsPipelineLibrary.graphicsPipelineLibraryIndependentInterpolationDecoration\n"
        "        && enableGpl;\n"
        "  }\n",
        "dxvk_device.cpp: default enableGraphicsPipelineLibrary off on Turnip while allowing DXVK_CONFIG override",
    )

    # 12. Guard against OOM NULL storage in DxvkImage / DxvkBuffer constructors:
    #     DxvkMemoryAllocator::createImageResource() and createBufferResource() return
    #     nullptr on VK_ERROR_OUT_OF_DEVICE_MEMORY (e.g. when hitting the KMD BO cap on
    #     8 GiB UMA devices). Passing nullptr straight into assignStorage() causes an
    #     immediate NULL dereference (0xC0000005) in both applications and Explorer.EXE
    #     instead of throwing DxvkError for D3D11Device::CreateTexture*/CreateBuffer
    #     to catch and return an error HRESULT cleanly.
    replace_once(
        root / "src/dxvk/dxvk_image.cpp",
        "    m_globalLayout = (m_info.sharing.mode != DxvkSharedHandleMode::Import)\n"
        "      ? m_info.initialLayout : m_info.layout;\n"
        "\n"
        "    assignStorage(allocateStorage());\n"
        "  }\n",
        "    m_globalLayout = (m_info.sharing.mode != DxvkSharedHandleMode::Import)\n"
        "      ? m_info.initialLayout : m_info.layout;\n"
        "\n"
        "    auto storage = allocateStorage();\n"
        "    if (!storage)\n"
        "      throw DxvkError(\"DxvkImage: Failed to allocate image storage\");\n"
        "\n"
        "    assignStorage(std::move(storage));\n"
        "  }\n",
        "dxvk_image.cpp: throw DxvkError on OOM NULL storage in DxvkImage ctor",
    )

    replace_once(
        root / "src/dxvk/dxvk_image.cpp",
        "    VkImageCreateInfo imageInfo = getImageCreateInfo(DxvkImageUsageInfo());\n"
        "    assignStorage(m_allocator->importImageResource(imageInfo, allocationInfo, imageHandle));\n"
        "  }\n",
        "    VkImageCreateInfo imageInfo = getImageCreateInfo(DxvkImageUsageInfo());\n"
        "    auto storage = m_allocator->importImageResource(imageInfo, allocationInfo, imageHandle);\n"
        "    if (!storage)\n"
        "      throw DxvkError(\"DxvkImage: Failed to import image storage\");\n"
        "\n"
        "    assignStorage(std::move(storage));\n"
        "  }\n",
        "dxvk_image.cpp: throw DxvkError on NULL imported storage in DxvkImage ctor",
    )

    replace_once(
        root / "src/dxvk/dxvk_buffer.cpp",
        "    // Create and assign actual buffer resource\n"
        "    assignStorage(allocateStorage());\n"
        "  }\n",
        "    // Create and assign actual buffer resource\n"
        "    auto storage = allocateStorage();\n"
        "    if (!storage)\n"
        "      throw DxvkError(\"DxvkBuffer: Failed to allocate buffer storage\");\n"
        "\n"
        "    assignStorage(std::move(storage));\n"
        "  }\n",
        "dxvk_buffer.cpp: throw DxvkError on OOM NULL storage in DxvkBuffer ctor",
    )

    replace_once(
        root / "src/dxvk/dxvk_buffer.cpp",
        "    assignStorage(allocator.importBufferResource(info, allocationInfo, importInfo));\n"
        "  }\n",
        "    auto storage = allocator.importBufferResource(info, allocationInfo, importInfo);\n"
        "    if (!storage)\n"
        "      throw DxvkError(\"DxvkBuffer: Failed to import buffer storage\");\n"
        "\n"
        "    assignStorage(std::move(storage));\n"
        "  }\n",
        "dxvk_buffer.cpp: throw DxvkError on NULL imported storage in DxvkBuffer ctor",
    )

    for name,(_,mid,out,edits) in overlay.items():
        path = root/name
        if path in done:
            continue
        s = path.read_bytes().decode()
        if digest(s) != mid:
            raise RuntimeError(f'P4 wrong intermediate {path}')
        for a,b in edits:
            if s.count(a) != 1:
                raise RuntimeError(f'P4 anchor {path}')
            s = s.replace(a,b)
        if digest(s) != out:
            raise RuntimeError(f'P4 wrong output {path}')
        path.write_bytes(s.encode())

    print("DXVK Adreno 740 UMD patches applied cleanly.")


if __name__ == "__main__":
    main()
