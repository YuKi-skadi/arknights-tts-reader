import type { ComponentType } from 'react';
import type { LucideIcon } from 'lucide-react';

export interface WorkspaceModuleDescriptor {
  id: string;
  title: string;
  shortTitle: string;
  subtitle: string;
  icon: LucideIcon;
  section: 'primary' | 'utility';
  order: number;
  shortcut?: string;
  component: ComponentType;
}

class WorkspaceModuleRegistry {
  private modules = new Map<string, WorkspaceModuleDescriptor>();

  register(desc: WorkspaceModuleDescriptor): void {
    this.modules.set(desc.id, desc);
  }

  list(section?: 'primary' | 'utility'): WorkspaceModuleDescriptor[] {
    const arr = Array.from(this.modules.values());
    const filtered = section ? arr.filter((m) => m.section === section) : arr;
    return filtered.sort((a, b) => a.order - b.order);
  }

  get(id: string): WorkspaceModuleDescriptor | undefined {
    return this.modules.get(id);
  }
}

export const moduleRegistry = new WorkspaceModuleRegistry();
