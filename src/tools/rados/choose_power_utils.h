#ifndef CHOOSE_POWER_UTILS_H_
#define CHOOSE_POWER_UTILS_H_

#include <algorithm>
#include <cctype>
#include <climits>
#include <cmath>
#include <fstream>
#include <string>

static const std::string choose_power_config_path =
    "/opt/rendezvous_config/choose_power_config.conf";

// Define a structure for power calculation parameters (add oid_num and use_rendezvous_hash)
struct PowerCalcConfig {
  double power_min = 0.2;           // Default minimum power value
  double power_max = 1.8;           // Default maximum power value
  double power_step = 0.05;         // Default step size
  unsigned hash_func_num = 3;       // Default number of hash functions
  int oid_num = 1000;               // New: Default number of objects
  bool use_rendezvous_hash = false; // New: Whether to use rendezvous hash
};

// Helper function: Remove leading and trailing spaces from a string
static std::string trim(const std::string &s) {
  auto start = s.begin();
  while (start != s.end() && std::isspace(*start)) {
    start++;
  }

  auto end = s.end();
  do {
    end--;
  } while (std::distance(start, end) > 0 && std::isspace(*end));

  return std::string(start, end + 1);
}

// Helper function: Convert string to boolean
static bool string_to_bool(const std::string &s) {
  std::string lower_s = s;
  std::transform(lower_s.begin(), lower_s.end(), lower_s.begin(), ::tolower);
  return (lower_s == "true" || lower_s == "1" || lower_s == "yes");
}

// Helper function: Update PowerCalcConfig configuration (handle新增oid_num and use_rendezvous_hash)
static void update_power_config(PowerCalcConfig &config, const std::string &key,
                                const std::string &value) {
  if (key == "power_min") {
    config.power_min = std::stod(value);
  } else if (key == "power_max") {
    config.power_max = std::stod(value);
  } else if (key == "power_step") {
    config.power_step = std::stod(value);
  } else if (key == "hash_func_num") {
    config.hash_func_num = std::stoi(value);
  } else if (key == "oid_num") {
    config.oid_num = std::stoi(value);
  } else if (key ==
             "use_rendezvous_hash") {
    config.use_rendezvous_hash = string_to_bool(value);
  }
}

// Internal configuration reading function (supports oid_num and use_rendezvous_hash)
static int read_pool_power_configs(const std::string &config_path,
                                   int target_pool_id,
                                   PowerCalcConfig &default_config,
                                   PowerCalcConfig &target_config) {
  std::ifstream file(config_path);
  if (!file.is_open()) {
    return -ENOENT;
  }

  std::string line;
  std::string current_section;
  int current_pool_id = -1;
  PowerCalcConfig current_config = default_config;
  bool found_target = false;

  while (std::getline(file, line)) {
    // 处理注释和空行
    size_t comment_pos = line.find(';');
    if (comment_pos != std::string::npos) {
      line = line.substr(0, comment_pos);
    }
    line = trim(line);
    if (line.empty()) {
      continue;
    }

    // Process segmentation [section]
    if (line.front() == '[' && line.back() == ']') {
      // Save the previous configuration
      if (current_pool_id != -1) {
        if (current_pool_id == target_pool_id) {
          target_config = current_config;
          found_target = true;
        }
        current_config = default_config;
        current_pool_id = -1;
      } else if (current_section == "default") {
        default_config = current_config;
        current_config = default_config;
      }

      current_section = trim(line.substr(1, line.size() - 2));

      // Parse pool.id
      if (current_section.substr(0, 5) == "pool.") {
        try {
          current_pool_id = std::stoi(current_section.substr(5));
        } catch (...) {
          current_pool_id = -1;
        }
      }
      continue;
    }

    // Parse key-value pairs
    size_t eq_pos = line.find('=');
    if (eq_pos == std::string::npos) {
      continue;
    }

    std::string key = trim(line.substr(0, eq_pos));
    std::string value = trim(line.substr(eq_pos + 1));

    // Update the current configuration (will process oid_num and use_rendezvous_hash)
    if (current_section == "default") {
      update_power_config(current_config, key, value);
    } else if (current_pool_id != -1) {
      update_power_config(current_config, key, value);
    }
  }

  // Process the last section
  if (current_pool_id != -1 && current_pool_id == target_pool_id) {
    target_config = current_config;
    found_target = true;
  } else if (current_section == "default") {
    default_config = current_config;
  }

  // If the target pool configuration is not found, the default one will be used.
  if (!found_target) {
    target_config = default_config;
  }

  return 0;
}

#endif