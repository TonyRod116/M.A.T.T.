import SwiftUI

struct ConversationLabel: View {
    let row: Conversation

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            WorkspaceMark(row: row, size: 38)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(row.title)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(1)
                    if (row.unreadCount ?? 0) > 0 {
                        Circle()
                            .fill(Desk.accent)
                            .frame(width: 6, height: 6)
                            .accessibilityLabel("Unread reply")
                    }
                }
                Text([row.projectName, row.provider.name].joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1)
                HStack(spacing: 5) {
                    if row.status == "running" {
                        Circle().fill(Desk.accent).frame(width: 5, height: 5)
                    }
                    let liveStep: String? = (row.status == "running" || row.status == "queued") ? row.progress : nil
                    let interruptedStep: String? = row.status == "interrupted" ? row.progress.map { "Last step: \($0)" } : nil
                    Text(liveStep ?? interruptedStep ?? row.activityLabel)
                        .font(.caption2.weight(row.status == "running" ? .semibold : .regular))
                        .foregroundStyle(row.status == "running" ? Desk.accent : Color.secondary)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 6)
            if let date = row.activityDate {
                Text(date, style: .time)
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .frame(maxHeight: .infinity, alignment: .top)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

struct ConversationInbox: View {
    let rows: [Conversation]
    let repositories: [Repository]
    let error: String?
    @Binding var pins: String
    @Binding var project: String?
    let connection: Credentials?
    var antigravityAvailable: Bool = false
    var localAiAvailable: Bool = false
    let refresh: () async -> Void
    let select: (Conversation) -> Void
    @State private var search = ""
    @State private var provider: Provider?
    @State private var pinnedOnly = false
    @State private var showingNewThread = false
    @State private var pickingProject = false
    @State private var projectSearch = ""

    private var projects: [String] {
        Set(rows.map(\.projectName) + repositories.map(\.name)).sorted {
            $0.localizedStandardCompare($1) == .orderedAscending
        }
    }

    private var pinnedIDs: Set<String> { Set(pins.split(separator: ",").map(String.init)) }
    private var filtered: [Conversation] {
        let term = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return rows.filter {
            (!pinnedOnly || pinnedIDs.contains($0.id))
                && (project == nil || $0.projectName == project)
                && (provider == nil || $0.provider == provider)
                && (term.isEmpty || [$0.title, $0.projectName, $0.provider.name, $0.activityLabel]
                    .joined(separator: " ").localizedStandardContains(term))
        }
        .sorted {
            let first = $0.updated ?? 0
            let second = $1.updated ?? 0
            return first == second ? $0.id < $1.id : first > second
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Desk.heading("Conversations")
                Spacer()
                if connection != nil {
                    Button { showingNewThread = true } label: {
                        Image(systemName: "square.and.pencil")
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(Desk.accent)
                            .frame(width: 36, height: 36)
                            .background(Desk.accentSoft, in: RoundedRectangle(cornerRadius: 11, style: .continuous))
                            .overlay {
                                RoundedRectangle(cornerRadius: 11, style: .continuous)
                                    .stroke(Desk.accent.opacity(0.28), lineWidth: 1)
                            }
                            .frame(width: 44, height: 44)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("New conversation")
                }
            }
            .padding(.horizontal, 20)

            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                TextField("Search threads, repos, or AI", text: $search)
                    .font(.subheadline)
                    .accessibilityLabel("Search conversations")
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                if !search.isEmpty {
                    Button { search = "" } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Clear search")
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .tactileCard(radius: 12)
            .padding(.horizontal, 20)

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    Button {
                        projectSearch = ""
                        pickingProject = true
                    } label: {
                        filterPill(project ?? "All projects", active: project != nil, hasMenu: true)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Filter by project")

                    Menu {
                        Button("All AI") { provider = nil }
                        ForEach(Provider.allCases, id: \.self) { choice in
                            Button(choice.name) { provider = choice }
                        }
                    } label: {
                        filterPill(provider?.name ?? "All AI", active: provider != nil, hasMenu: true)
                    }

                    if !pinnedIDs.isEmpty {
                        Button { pinnedOnly.toggle() } label: {
                            filterPill("Pinned", active: pinnedOnly, hasMenu: false)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 20)
            }

            threads
        }
        .task { await refresh() }
        .sheet(isPresented: $pickingProject) {
            NavigationStack {
                List {
                    Button("All projects") { project = nil; pickingProject = false }
                    ForEach(projects.filter { projectSearch.isEmpty || $0.localizedStandardContains(projectSearch) },
                            id: \.self) { choice in
                        Button {
                            project = choice
                            pickingProject = false
                        } label: {
                            HStack {
                                Text(choice).foregroundStyle(.primary)
                                Spacer()
                                if project == choice { Image(systemName: "checkmark").foregroundStyle(Desk.accent) }
                            }
                        }
                    }
                }
                .searchable(text: $projectSearch, prompt: "Find a project")
                .navigationTitle("Projects")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { pickingProject = false } } }
            }
            .tint(Desk.accent)
        }
        .sheet(isPresented: $showingNewThread) {
            if let connection {
                NewThreadSheet(
                    repositories: repositories,
                    initialProject: project,
                    antigravityAvailable: antigravityAvailable,
                    localAiAvailable: localAiAvailable,
                    client: JarvisClient(connection: connection)
                ) { row in
                    showingNewThread = false
                    select(row)
                }
                .tint(Desk.accent)
            }
        }
    }

    private func filterPill(_ title: String, active: Bool, hasMenu: Bool) -> some View {
        HStack(spacing: 4) {
            Text(title).lineLimit(1)
            if hasMenu {
                Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold))
            }
        }
        .font(.caption.weight(.medium))
        .foregroundStyle(active ? Desk.accent : Color.secondary)
        .padding(.horizontal, 11)
        .padding(.vertical, 6)
        .background(active ? Desk.accentSoft : Desk.surface, in: Capsule())
        .overlay {
            Capsule().stroke(active ? Desk.accent.opacity(0.35) : Desk.line, lineWidth: 1)
        }
    }

    private var threads: some View {
        let visible = filtered
        let days = Dictionary(grouping: visible.filter { pinnedOnly || !pinnedIDs.contains($0.id) }) { row in
            row.activityDate.map { Calendar.current.startOfDay(for: $0) } ?? .distantPast
        }
        return List {
            if let error {
                Section {
                    Button("Try again") { Task { await refresh() } }
                        .foregroundStyle(Desk.accent)
                    Text(error).font(.caption).foregroundStyle(.secondary)
                }
                .listRowBackground(Desk.surface)
                .listRowSeparatorTint(Desk.line)
            }
            let pinned = pinnedOnly ? [] : visible.filter { pinnedIDs.contains($0.id) }
            if !pinned.isEmpty {
                Section {
                    ForEach(pinned) { row in conversationRow(row) }
                } header: {
                    sectionHeader("Pinned")
                }
            }
            ForEach(days.keys.sorted(by: >), id: \.self) { date in
                Section {
                    ForEach(days[date] ?? []) { row in conversationRow(row) }
                } header: {
                    sectionHeader(dayLabel(date))
                }
            }
            if visible.isEmpty && error == nil {
                Text(rows.isEmpty ? "Your computer’s threads will land here." : "No sign of that thread.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .listRowBackground(Color.clear)
            }
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(10)
        .contentMargins(.top, 2, for: .scrollContent)
        .scrollContentBackground(.hidden)
        .scrollDismissesKeyboard(.interactively)
        .refreshable { await refresh() }
    }

    private func sectionHeader(_ title: String) -> some View {
        Text(title)
            .font(.caption.weight(.semibold))
            .foregroundStyle(.secondary)
            .textCase(nil)
    }

    private func dayLabel(_ date: Date) -> String {
        if date == .distantPast { return "Date unavailable" }
        if Calendar.current.isDateInToday(date) { return "Today" }
        if Calendar.current.isDateInYesterday(date) { return "Yesterday" }
        return date.formatted(.dateTime.month(.abbreviated).day().year().locale(Locale(identifier: "en_US")))
    }

    private func conversationRow(_ row: Conversation) -> some View {
        Button { select(row) } label: { ConversationLabel(row: row).padding(.vertical, 3) }
            .buttonStyle(.plain)
            .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
            .listRowBackground(Desk.surface)
            .listRowSeparatorTint(Desk.line)
            .swipeActions(edge: .trailing) {
                Button {
                    var ids = pinnedIDs
                    if ids.contains(row.id) { ids.remove(row.id) }
                    else { ids.insert(row.id) }
                    pins = ids.sorted().joined(separator: ",")
                } label: {
                    Label(pinnedIDs.contains(row.id) ? "Unpin" : "Pin", systemImage: "pin")
                }
                .tint(Desk.color(row.persona))
            }
    }
}

struct NewThreadSheet: View {
    let repositories: [Repository]
    let initialProject: String?
    var antigravityAvailable: Bool = false
    var localAiAvailable: Bool = false
    let client: JarvisClient
    let open: (Conversation) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var id = UUID().uuidString.lowercased()
    @State private var title = ""
    @State private var selectedRepoID: String = ""
    @State private var selectedPersona: Persona = .jarvis
    @State private var provider: Provider = .openai
    @State private var saving = false
    @State private var error: String?

    private var chosenRepo: Repository? {
        repositories.first { $0.id == selectedRepoID }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Workspace") {
                    if !repositories.isEmpty {
                        Picker("Project", selection: $selectedRepoID) {
                            Text("M.A.T.T. (General)").tag("")
                            ForEach(repositories) { repo in
                                Text(repo.name).tag(repo.id)
                            }
                        }
                    } else {
                        Picker("Workspace", selection: $selectedPersona) {
                            ForEach(Persona.allCases) { persona in
                                Text(persona.project).tag(persona)
                            }
                        }
                    }
                    Picker("AI", selection: $provider) {
                        Text("Codex").tag(Provider.openai)
                        Text("Claude").tag(Provider.claude)
                        if antigravityAvailable {
                            Text("Antigravity").tag(Provider.gemini)
                        }
                        if localAiAvailable {
                            Text("Local AI (0 quota)").tag(Provider.local)
                        }
                    }
                }
                .disabled(saving)
                Section("Title") {
                    TextField("Conversation title", text: $title)
                }
                .disabled(saving)
                if let error {
                    Section {
                        Text(error).font(.footnote).foregroundStyle(Desk.danger)
                    }
                }
            }
            .navigationTitle("New thread")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Open") { Task { await create() } }
                        .disabled(saving || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .onAppear {
                if let initialProject, let match = repositories.first(where: { $0.name == initialProject }) {
                    selectedRepoID = match.id
                }
            }
            .onChange(of: title) { _, _ in id = UUID().uuidString.lowercased() }
            .onChange(of: provider) { _, _ in id = UUID().uuidString.lowercased() }
            .onChange(of: selectedRepoID) { _, _ in id = UUID().uuidString.lowercased() }
        }
        .interactiveDismissDisabled(saving)
    }

    private func create() async {
        guard !saving else { return }
        saving = true
        error = nil
        defer { saving = false }
        do {
            let persona = chosenRepo?.persona ?? selectedPersona
            let row = try await client.create(
                id: id, persona: persona, title: title, provider: provider, repository: chosenRepo?.id
            )
            open(row)
        } catch {
            self.error = error.localizedDescription
        }
    }
}
